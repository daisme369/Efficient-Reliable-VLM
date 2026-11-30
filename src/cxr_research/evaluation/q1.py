"""Score saved Q1 predictions against the locked references by stable row ID."""

from collections import Counter
import json
import math
from statistics import fmean

from cxr_research.utils.errors import ContractError
from cxr_research.utils.hashing import digest


TASKS = ("findings", "vqa", "grounding")
CHEXBERT_LABELS = (
    "Enlarged Cardiomediastinum", "Cardiomegaly", "Lung Opacity", "Lung Lesion",
    "Edema", "Consolidation", "Pneumonia", "Atelectasis", "Pneumothorax",
    "Pleural Effusion", "Pleural Other", "Fracture", "Support Devices", "No Finding",
)
INVALID_OUTPUTS = {"invalid_output", "missing_prediction", "generation_error", "missing_part", "invalid_part"}


def _row_index(rows):
    index = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("sample_id"), str)
                or not row["sample_id"] or row.get("task") not in TASKS):
            raise ContractError("Q1 scoring needs typed rows with a stable sample ID and supported task")
        if row["sample_id"] in index:
            raise ContractError("duplicate Q1 scoring row ID")
        index[row["sample_id"]] = row
    return index


def _decode(text):
    def unique_object(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate JSON key")
        return value

    try:
        return json.loads(text, object_pairs_hook=unique_object) if text else None
    except (ValueError, RecursionError):
        return None


def _answer_parts(value):
    def part_valid(part):
        return (isinstance(part, dict) and isinstance(part.get("text"), str)
                and isinstance(part.get("obs_entities", []), list)
                and all(isinstance(tag, str) for tag in part.get("obs_entities", []))
                and not part.get("localization")
                and isinstance(part.get("sub_answers", []), list)
                and all(part_valid(child) for child in part.get("sub_answers", [])))

    def has_text(part):
        return bool(part["text"].strip()) or any(map(has_text, part.get("sub_answers", [])))

    parts = value.get("answers") if isinstance(value, dict) else None
    try:
        return parts if isinstance(parts, list) and all(map(part_valid, parts)) and any(map(has_text, parts)) else None
    except RecursionError:
        return None


def _image_sizes(row):
    images = row.get("images")
    if not isinstance(images, list) or not images:
        raise ContractError("Q1 score row has no image geometry")
    sizes = {}
    for image in images:
        if not isinstance(image, dict) or not isinstance(image.get("dicom_id"), str):
            raise ContractError("Q1 score row has invalid image geometry")
        size = image.get("width"), image.get("height")
        if any(type(side) is not int or side <= 0 for side in size) or image["dicom_id"] in sizes:
            raise ContractError("Q1 score row has invalid image geometry")
        sizes[image["dicom_id"]] = size
    return sizes


def _ordinal_path(value):
    if isinstance(value, list) and value and all(type(item) is int and item >= 0 for item in value):
        return tuple(value)
    return None


def _native_boxes(value, width, height):
    if not isinstance(value, list) or not value:
        return None
    boxes = []
    for box in value:
        if (not isinstance(box, list) or len(box) != 4
                or any(type(point) not in (int, float) or not math.isfinite(point) for point in box)):
            return None
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
            return None
        boxes.append(tuple(box))
    return boxes


def _parts_by_path(value):
    parts = value.get("parts") if isinstance(value, dict) else None
    if not isinstance(parts, list):
        return None
    by_path = {}
    for part in parts:
        path = _ordinal_path(part.get("path")) if isinstance(part, dict) else None
        if path is None:
            return None
        by_path[path] = None if path in by_path else part
    return by_path


def _prediction(row):
    if row is None:
        return None, "missing_prediction"
    if row.get("error"):
        return None, "generation_error"
    output = row.get("output")
    if not isinstance(output, str) or not output.strip():
        return None, "invalid_output"
    return output, None


def _finite_score(score):
    return score is not None and math.isfinite(score) and 0 <= score <= 1


def _summary(items):
    eligible = [key for key, value, status in items if status != "invalid_reference"]
    scored = [(key, value) for key, value, _ in items if value is not None]
    reasons = Counter(status for _, _, status in items)
    return {
        "score": fmean(value for _, value in scored) if scored else None,
        "unit": "fraction",
        "eligible": len(eligible),
        "scored": len(scored),
        "invalid_references": reasons["invalid_reference"],
        "invalid_outputs": sum(reasons[reason] for reason in INVALID_OUTPUTS),
        "scorer_errors": len(eligible) - len(scored),
        "eligible_ids_sha256": digest(sorted(eligible)),
        "scored_ids_sha256": digest(sorted(key for key, _ in scored)),
        "status_counts": dict(reasons),
    }


def _aligned(outputs, items):
    if len(outputs) != len(items):
        raise ContractError("Q1 scorer returned a different number of results than submitted")
    return zip(items, outputs)


def _findings(items, radgraph, chexbert, details):
    radgraph_items, chexbert_items, pending = [], [], []
    for row, output, status in items:
        key = (row["sample_id"],)
        reference = row.get("target")
        if not isinstance(reference, str) or not reference.strip():
            radgraph_items.append((key, None, "invalid_reference"))
            chexbert_items.append((key, None, "invalid_reference"))
            continue
        pending.append((key, output, reference, status))
        if status:
            radgraph_items.append((key, 0.0, status))
    paired = [(hyp, ref) for _, hyp, ref, status in pending if status is None]
    radgraph_keys = [key for key, _, _, status in pending if status is None]
    for key, value in _aligned(radgraph(paired) if paired else [], radgraph_keys):
        scored = _finite_score(value)
        radgraph_items.append((key, float(value) if scored else None, "scored" if scored else "scorer_error"))

    texts = list(dict.fromkeys(text for _, hyp, ref, _ in pending for text in (hyp, ref) if text is not None))
    labels = dict(_aligned(chexbert(texts) if texts else [], texts))
    ref_support = [0] * len(CHEXBERT_LABELS)
    pred_support = [0] * len(CHEXBERT_LABELS)
    tp = fp = fn = 0
    for key, hyp, ref, status in pending:
        pred = labels.get(hyp) if status is None else [0] * len(CHEXBERT_LABELS)
        gold = labels.get(ref)
        if any(vector is None for vector in (pred, gold)):
            chexbert_items.append((key, None, "scorer_error"))
            continue
        if any(len(vector) != len(CHEXBERT_LABELS) or any(label not in (0, 1) for label in vector)
               for vector in (pred, gold)):
            raise ContractError("CheXbert backend did not return fourteen binary labels")
        true_pos = false_pos = false_neg = 0
        for index, (a, b) in enumerate(zip(pred, gold)):
            pred_support[index] += a
            ref_support[index] += b
            true_pos += a and b
            false_pos += a and not b
            false_neg += not a and b
        tp += true_pos
        fp += false_pos
        fn += false_neg
        chexbert_items.append((key, 0.0, status or "scored"))
        details.append({"metric": "chexbert_f1", "sample_id": key[0], "status": status or "scored",
                        "tp": true_pos, "fp": false_pos, "fn": false_neg})

    chexbert_summary = _summary(chexbert_items)
    chexbert_summary["invalid_outputs"] = sum(status is not None for _, _, _, status in pending)
    chexbert_summary["score"] = (2 * tp / (2 * tp + fp + fn)) if tp or fp or fn else None
    chexbert_summary.update(positive_confusion={"tp": tp, "fp": fp, "fn": fn}, label_support={
        label: {"prediction": pred, "reference": ref}
        for label, pred, ref in zip(CHEXBERT_LABELS, pred_support, ref_support)
    })
    details.extend({"metric": "chexbert_f1", "sample_id": key[0], "status": status}
                   for key, score, status in chexbert_items if score is None)
    _record(details, "radgraph_f1", radgraph_items)
    return {"radgraph_f1": _summary(radgraph_items), "chexbert_f1": chexbert_summary}


def _vqa(items, radstruc, details):
    logical_items, entity_items, pending = [], [], []
    for row, output, status in items:
        key = (row["sample_id"],)
        reference = _answer_parts(row.get("target"))
        prediction = _answer_parts(_decode(output))
        if reference is None:
            logical_items.append((key, None, "invalid_reference"))
            entity_items.append((key, None, "invalid_reference"))
        elif prediction is None:
            logical_items.append((key, 0.0, status or "invalid_output"))
            entity_items.append((key, 0.0, status or "invalid_output"))
        else:
            pending.append((key[0], prediction, reference, _image_sizes(row)))
    for (sample_id, _, _, _), (logical, entity, reason) in _aligned(radstruc(pending) if pending else [], pending):
        key = (sample_id,)
        if reason in {"invalid_output", "invalid_reference"}:
            value = 0.0 if reason == "invalid_output" else None
            logical_items.append((key, value, reason))
            entity_items.append((key, value, reason))
            continue
        for items, value in ((logical_items, logical), (entity_items, entity)):
            scored = _finite_score(value)
            items.append((key, float(value) if scored else None, "scored" if scored else reason or "scorer_error"))
    _record(details, "radstrucvqa_logical_f1", logical_items)
    _record(details, "radstrucvqa_entity_f1", entity_items)
    return {"radstrucvqa_logical_f1": _summary(logical_items), "radstrucvqa_entity_f1": _summary(entity_items)}


def _grounding(items, details):
    from cxr_research.evaluation.m1 import box_iou, parse_boxes

    scores = []
    unmatched_parts = 0
    for row, output, status in items:
        sizes = _image_sizes(row)
        if len(sizes) != 1:
            raise ContractError("grounding row must name exactly one image frame")
        width, height = next(iter(sizes.values()))
        reference = _parts_by_path(row.get("target"))
        if not reference:
            scores.append(((row["sample_id"],), None, "invalid_reference"))
            continue
        prediction = _parts_by_path(_decode(output))
        unmatched_parts += len(prediction.keys() - reference.keys()) if prediction else 0
        for path, ref in reference.items():
            key = (row["sample_id"], *path)
            target = _native_boxes(ref.get("boxes_px"), width, height) if ref else None
            if target is None:
                scores.append((key, None, "invalid_reference"))
            elif prediction is None:
                scores.append((key, 0.0, status or "invalid_output"))
            elif path not in prediction:
                scores.append((key, 0.0, "missing_part"))
            else:
                part = prediction[path]
                boxes = parse_boxes(json.dumps(part.get("boxes"))) if part else None
                if boxes:
                    native = [tuple(coord * axis / 1000 for coord, axis in zip(box, (width, height, width, height)))
                              for box in boxes]
                    scores.append((key, box_iou(native, target), "scored"))
                else:
                    scores.append((key, 0.0, "invalid_part"))
    _record(details, "miou", scores)
    accuracy = [(key, float(value >= 0.5) if value is not None else None, status) for key, value, status in scores]
    _record(details, "acc_at_iou_0_5", accuracy)
    return {"miou": _summary(scores) | {"unmatched_predicted_parts": unmatched_parts},
            "acc_at_iou_0_5": _summary(accuracy) | {"unmatched_predicted_parts": unmatched_parts}}


def _record(details, metric, items):
    for (sample_id, *path), value, status in items:
        detail = {"metric": metric, "sample_id": sample_id, "score": value, "status": status}
        if path:
            detail["path"] = path
        details.append(detail)


def score_rows(manifest, predictions, *, radgraph, chexbert, radstruc):
    """Return aggregate metrics and a separate private row-level audit."""
    rows = _row_index(manifest)
    outputs = _row_index(predictions)
    for sample_id, pred in outputs.items():
        if sample_id not in rows or pred["task"] != rows[sample_id]["task"]:
            raise ContractError("Q1 predictions contain a row absent from the matching task manifest")
        if "images" in pred and list(_image_sizes(pred).items()) != list(_image_sizes(rows[sample_id]).items()):
            raise ContractError("Q1 predictions do not use the matching image frame")

    by_task = {task: [] for task in TASKS}
    for sample_id, row in rows.items():
        by_task[row["task"]].append((row, *_prediction(outputs.get(sample_id))))
    details = []
    metrics = _findings(by_task["findings"], radgraph, chexbert, details)
    metrics.update(_vqa(by_task["vqa"], radstruc, details))
    metrics.update(_grounding(by_task["grounding"], details))
    return metrics, details
