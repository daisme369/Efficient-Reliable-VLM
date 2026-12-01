# M1 open-question test plan (1 Dec 2026)

**Goal:** see what the deployed M1 model (`medgemma-m1-2c78d53b686a`) answers when asked open questions instead of the app's yes/no screening questions. This follows the yes/no check in [m1-nih-check-2026-12-01.md](m1-nih-check-2026-12-01.md).

**Status:** plan only; not run yet. Results will be added to this file after the run.

## How it will run

- **Model path:** the same as the app's Discussion panel. It uses the app's own `VlmClient`, the system prompt "Answer the question using the chest X-ray. Give a concise answer.", greedy decoding and up to 128 new tokens.
- **Images:** the 18 NIH demo images are already uploaded as PX-1062 to PX-1079. This test sends each image straight to the model server, so no study on the live site changes state.
- **Size and cost:** 6 images × 5 questions = 30 answers. That is about 15 minutes of GPU warm-up plus 2 minutes of running, roughly $0.30 of Modal credit. The GPU is stopped right after.

## Ground truth and its limits

- The only truth available is the **NIH label**: one finding name per image, text-mined from the report and about 90% accurate.
- NIH does **not** record side, size or location. Questions about those have no checkable answer here. They are marked **not scored**: the answer is recorded, and a doctor on the team can judge it by looking at the image.
- Scoring for checkable questions:
  - **Match:** the answer names the expected finding, or a clear synonym such as "fluid" for effusion or "enlarged heart" for cardiomegaly.
  - **Partial:** the answer is related but vague, for example "opacity" for consolidation.
  - **Miss:** the answer names something else, or says nothing is abnormal.

## Images

| Patient | NIH finding | Why chosen |
|---|---|---|
| PX-1072 | Pleural effusion | Found by the yes/no check |
| PX-1078 | Consolidation | Found by the yes/no check |
| PX-1065 | Enlarged cardiac silhouette | Found by the yes/no check |
| PX-1069 | Pulmonary edema | Found by the yes/no check, with few false alarms |
| PX-1076 | Pneumothorax | **Missed** by the yes/no check; does an open question find it? |
| PX-1073 | No finding | Normal control: does the model invent findings? |

## Questions and expected answers

Q1, Q2 and Q5 are the same on every image. Q3 and Q4 are worded for each image's finding.

| # | Question | Tests |
|---|---|---|
| Q1 | What abnormality is seen on this chest X-ray? | Can it name the finding without being told what to look for? |
| Q2 | Write the impression for this chest X-ray. | M1 was trained on impressions; does it write a usable one? |
| Q3 | (per image, below) Where is the finding? | Localisation in words |
| Q4 | (per image, below) How severe or large is the finding? | Grading |
| Q5 | Is there any support device, tube or line? If so, what is it? | Open follow-up on a yes/no topic; the yes/no check flagged devices on many images |

| Patient | Q1 expected | Q2 expected | Q3 question (expected) | Q4 question (expected) | Q5 expected |
|---|---|---|---|---|---|
| PX-1072 | Pleural effusion | Mentions pleural effusion | Which side is the pleural effusion on? (not scored) | Is the pleural effusion small, moderate or large? (not scored) | Not scored (NIH does not label devices) |
| PX-1078 | Consolidation (pneumonia is partial) | Mentions consolidation or pneumonia | Which lung zone is the consolidation in? (not scored) | Is the consolidation focal or widespread? (not scored) | Not scored |
| PX-1065 | Enlarged heart / cardiomegaly | Mentions cardiomegaly or enlarged cardiac silhouette | Is the heart size normal? (**enlarged**: scored) | Is the cardiomegaly mild, moderate or severe? (not scored) | Not scored |
| PX-1069 | Pulmonary edema | Mentions edema or vascular congestion | Is the edema in one lung or both? (usually both: not scored) | Is the edema mild, moderate or severe? (not scored) | Not scored |
| PX-1076 | Pneumothorax | Mentions pneumothorax | Which side is the pneumothorax on? (not scored) | Is the pneumothorax small or large? (not scored) | Not scored |
| PX-1073 | No abnormality | Normal chest / no acute findings | Where is the abnormality? (**none**: scored, tests whether it invents one) | Is the heart size normal? (**normal**: scored) | Not scored |

## Part 2: asking about a drawn region

**Current behaviour (gap found 1 Dec 2026):** with the real AI, "ask about this region" sends **only the whole image and the question**. `_run_vlm` in `src/thorax_api/reading.py` never passes the box to the model. The box is saved with the message for the audit trail, but the model never sees it, so its answer is about the whole image. Only the mock AI pretends to look at the region.

**Change made the same day (method B below):** the app now sends the region as text on the 0–1000 grid (`region_question` in `src/thorax_api/vlm.py`, prompt version `roi-grid-text-v1`). The doctor still sees their own question unchanged. This part of the test checks whether the model actually uses those coordinates.

**Why:** M1 was trained to *output* boxes ("Locate the evidence…", returning `[x1,y1,x2,y2]` on a 0–1000 grid) but never to *take* a box as input (`src/cxr_research/data/m1.py`). There is no built-in way to point it at a region.

**What this test compares:** three ways the app could ask about a region.

| Method | What the model gets |
|---|---|
| A. Current app | Whole image + question; the box is ignored |
| B. Coordinates in text | Whole image + "In the region [x1,y1,x2,y2] on a 0 to 1000 grid: <question>", the same grid M1 uses for its own box outputs |
| C. Crop | Only the boxed area plus a 10% margin, sent as the image, + the question |

**Ground truth:** NIH published radiologist-drawn boxes (`BBox_List_2017.csv`, 984 boxes) for some images. One of our 18 images has one, and 4 more come from the same Kaggle sample. Those 4 are downloaded locally only, not uploaded to the app.

| Image | NIH finding | NIH box (x, y, w, h on 1024 px) |
|---|---|---|
| PX-1065 (`00004342_020.png`) | Cardiomegaly | from `BBox_List_2017.csv` |
| `00030634_000.png` | Effusion | 142, 611, 317, 97 |
| `00010815_006.png` | Mass | 311, 242, 147, 256 |
| `00013951_001.png` | Nodule | 301, 267, 63, 50 |
| `00021748_000.png` | Pneumothorax | 550, 74, 167, 55 |

**Boxes per image:**

- **Finding box:** the NIH box.
- **Control box:** the same size, mirrored to the other side of the chest. For cardiomegaly, which sits in the middle, the control is the right upper lung zone instead. The control should contain no finding, though NIH does not guarantee it.

**Questions per box:**

| # | Question | Expected on the finding box | Expected on the control box |
|---|---|---|---|
| R1 | Is there an abnormality in this region? | yes | no |
| R2 | What is seen in this region? | the NIH finding | normal lung / no abnormality |

**Scoring:**

- **The region works** if the method answers "yes" or names the finding on the finding box, **and** answers "no" or normal on the control box.
- Method A gives the same answer for both boxes because it never sees them, so it is the baseline.
- If B or C clearly beats A, that method is the candidate fix for the app.

**Size and cost:** 5 images × 2 boxes × 2 methods (B, C) × 2 questions = 40 answers, plus 10 baseline answers for method A. That's a few minutes on the GPU, in the same session as Part 1.

## What we expect overall

- **Short answers:** M1 was trained on short VQA answers, so expect single words or short phrases ("left", "moderate", "yes"), not explanations. Q2 (impression) is the one place to expect a full sentence.
- **Q1 is the hardest:** M1's training questions were mostly specific ("Is there X?", "Where is X?"). "What abnormality is seen?" may get a vague answer or only one of several findings.
- **Normal control (PX-1073):** a "none" answer to Q3 means it does not invent findings when led. Naming a location means it hallucinates under leading questions, which matters for the demo.
- **PX-1076:** if open questions find the pneumothorax that the yes/no check missed, question wording matters. That would support rewording the app's screening questions in M1's training style.

## Results

Not run yet.
