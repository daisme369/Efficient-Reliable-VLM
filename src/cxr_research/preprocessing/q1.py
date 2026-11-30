"""The Q1 manifest reader and shared MedGemma chat preprocessing."""

from __future__ import annotations

from array import array
import json
from pathlib import Path

from PIL import Image
from torch.utils.data import Dataset

from cxr_research.preprocessing.medgemma import answer_labels
from cxr_research.utils.errors import ContractError


PROMPTS = {
    "findings": (
        "Write the FINDINGS section of a chest radiograph report for this study. "
        "Consider the supplied current-study views in order. Return only the findings text."
    ),
    "vqa": (
        'Answer the chest radiograph question as JSON: {"answers":[answer,...]}. '
        "Use the ordered QBA answer structure, including sub_answers when applicable, "
        "and retain answer text, obs_entities, positiveness, certainty, answer_type and answer_level. "
        "Do not include localization, source identifiers, markdown or commentary."
    ),
    "grounding": (
        'Locate the anatomy relevant to the question in this image. Return only JSON: '
        '{"parts":[{"path":[0],"boxes":[[x1,y1,x2,y2]]}]}. Use zero-based ordinal paths in '
        "answer order: [0] denotes the first answer, and [0,1] its second direct sub-answer. "
        "Use integer XYXY coordinates on a 0 to 1000 grid measured from the top-left. "
        "Include all boxes for each localized part."
    ),
}


class InputTooLong(ContractError):
    """The complete input exceeds the declared budget."""


class Q1Dataset(Dataset):
    """Random access to large uncompressed split JSONL files by byte offset."""

    def __init__(self, manifest: Path, split: str):
        self.manifest, self.split = manifest, split
        self.offsets = array("Q")
        self.stream = None
        with manifest.open("rb") as stream:
            while (line := stream.readline()):
                self.offsets.append(stream.tell() - len(line))
        if not self.offsets:
            raise ContractError(f"Q1 {split} manifest is empty")

    def __len__(self):
        return len(self.offsets)

    def __getstate__(self):
        return {**vars(self), "stream": None}

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def __getitem__(self, index):
        if self.stream is None:
            self.stream = self.manifest.open("rb")
        self.stream.seek(self.offsets[index])
        row = json.loads(self.stream.readline())
        if row["split"] != self.split or row["task"] not in PROMPTS:
            raise ContractError("Q1 row has an invalid split or task")
        if not row["images"] or (row["task"] != "findings" and len(row["images"]) != 1):
            raise ContractError("Q1 row has an invalid view count for its task")
        return row


def target_text(row: dict) -> str:
    target = row["target"]
    if row["task"] == "findings":
        if not isinstance(target, str) or not target.strip():
            raise ContractError("Q1 findings row has an empty or invalid target")
        return target
    if row["task"] == "grounding":
        target = {"parts": [{"path": part["path"], "boxes": part["boxes"]} for part in target["parts"]]}
        if not target["parts"] or any(not part["boxes"] for part in target["parts"]):
            raise ContractError("Q1 grounding row has an empty target")
    elif not target["answers"]:
        raise ContractError("Q1 VQA row has an empty target")
    return json.dumps(target, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class Q1Collator:
    def __init__(self, processor, data_root: Path, max_length: int):
        self.processor, self.data_root, self.max_length = processor, data_root.resolve(), max_length

    def _images(self, references):
        images = []
        for ref in references:
            path = (self.data_root / ref["path"]).resolve()
            if not path.is_relative_to(self.data_root):
                raise ContractError("Q1 image resolves outside the data root")
            with Image.open(path) as image:
                if image.size != (ref["width"], ref["height"]):
                    raise ContractError("Q1 image dimensions differ from its manifest frame")
                images.append(image.convert("RGB"))
        return images

    def _chats(self, rows, *, supervised: bool):
        chats = []
        for row in rows:
            task = row["task"]
            instruction = PROMPTS[task]
            if task != "findings":
                instruction += "\n\nQuestion: " + row["question"]
            messages = [{"role": "user", "content": [
                *({"type": "image"} for _ in row["images"]),
                {"type": "text", "text": instruction},
            ]}]
            if supervised:
                messages.append({"role": "assistant", "content": [{"type": "text", "text": target_text(row)}]})
            chats.append(self.processor.apply_chat_template(messages, tokenize=False,
                         add_generation_prompt=not supervised))
        return chats

    def _encode(self, rows, images, *, supervised: bool):
        batch = self.processor(text=self._chats(rows, supervised=supervised), images=images,
                               return_tensors="pt", padding=True, truncation=False,
                               add_special_tokens=False, do_pan_and_scan=False)
        if batch["input_ids"].shape[-1] > self.max_length:
            raise InputTooLong("Q1 input exceeds the token budget with truncation disabled")
        return batch

    def prompt_batch(self, rows):
        return self._encode(rows, [self._images(row["images"]) for row in rows], supervised=False)

    def text_batch(self, rows, *, supervised: bool):
        # The pinned Gemma3 processor applies this expansion when pan-and-scan is off.
        chats = [chat.replace(self.processor.boi_token, self.processor.full_image_sequence)
                 for chat in self._chats(rows, supervised=supervised)]
        return self.processor.tokenizer(chats, return_tensors="pt", padding=True,
                                       truncation=False, add_special_tokens=False)

    def __call__(self, rows):
        images = [self._images(row["images"]) for row in rows]
        full = self._encode(rows, images, supervised=True)
        prompt = self.text_batch(rows, supervised=False)
        labels = answer_labels(full["input_ids"], full["attention_mask"],
                               prompt["input_ids"], prompt["attention_mask"])
        tokenizer = self.processor.tokenizer
        for name in ("boi_token", "eoi_token", "image_token"):
            token = tokenizer.special_tokens_map.get(name) or getattr(self.processor, name, None)
            if token and (labels == tokenizer.convert_tokens_to_ids(token)).any():
                raise ContractError("Q1 target contains a reserved image token")
        if not (labels.ne(-100).sum(dim=1) > 0).all():
            raise ContractError("Q1 row contains no supervised answer tokens")
        full["labels"] = labels
        return full
