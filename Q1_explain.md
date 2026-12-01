# Q1 experiment design

Q1 builds the first working version of the chest X-ray assistant. When a user selects **Analyze**, the system generates findings from the study images and shows where a localized finding belongs on the image. The user can then ask questions about the same study. Visual question answering (VQA) is the primary capability. Findings generation supports the initial analysis, and anatomical boxes support the findings with a location the user can inspect.

For the data review, approval, training, and evaluation procedure, see the [Q1 handoff](HANDOFF.md).

## One model learns three tasks

Q1 fine-tunes **MedGemma 1.5 4B Instruct** (`google/medgemma-1.5-4b-it`) with one fresh LoRA adapter. MedGemma takes images and text in the same conversation. Its vision encoder and multimodal projector provide image features to the language model, which generates the findings text, structured answer, or box coordinates requested by the instruction. Start with the base checkpoint and pin its revision and the matching processor. [MedGemma model card](https://huggingface.co/google/medgemma-1.5-4b-it)

Use supervised multi-task instruction fine-tuning. Mix examples from the three tasks in one training run, with a task-specific instruction for each example. The loss applies to the assistant's target tokens. The base model, vision encoder, and projector stay frozen. The repository's unquantized BF16 profile uses BF16 for the base weights and mixed-precision compute, with LoRA on the language model's attention and MLP projections. The loader keeps trainable adapter parameters in FP32 for stability. Select throughput settings on the training GPU using the actual Q1 sample mix. [Model loader](src/cxr_research/models/medgemma.py) · [BF16 profile](configs/README.md#medgemma-bf16-lora-profile)

| Task | What the model receives | What it learns to generate |
| --- | --- | --- |
| Findings generation | Study images selected by the approved view policy and a findings instruction | The `FINDINGS` section from the final MIMIC-CXR report |
| VQA | The selected image or views and a QBA question | Answer text and structured answer parts, including finding tags used in evaluation |
| Anatomy grounding | The specific image and an instruction that identifies the target | One or more boxes for the relevant anatomical region on that image |

At inference, the model generates findings from the image and instruction. The original report supplies the training target and evaluation reference. To show evidence in **Analyze**, associate the box with a specific generated finding and its image. For example, the finding *"Possible left basilar opacity"* may point to an anatomical box for the left lung base. The text carries the observation and its uncertainty. The box marks the relevant anatomy. To evaluate this interaction, exercise the link from a generated finding to its image and box alongside the standalone grounding task.

## Why QBA and MIMIC-CXR fit together

MIMIC-CXR-JPG supplies the images. For studies with a usable `FINDINGS` section, the original MIMIC-CXR report supplies the findings reference. MIMIC-Ext-CXR-QBA supplies questions, structured answers, and anatomical localization when available. QBA links boxes to particular answer parts and images using localization sources that include Chest ImaGenome. Q1 can use those links directly for grounding supervision. [MIMIC-CXR-JPG](https://physionet.org/content/mimic-cxr-jpg/2.1.0/) · [MIMIC-CXR reports](https://physionet.org/content/mimic-cxr/2.1.0/) · [QBA methods and file formats](https://physionet.org/content/mimic-ext-cxr-qba/1.0.1/)

The three IDs answer different questions. `subject_id` determines the split for all records from the same patient. `study_id` identifies the study described by the report. `dicom_id` identifies the exact JPEG associated with a QBA box. Each task can use its own eligible records. A question with a usable answer can contribute to VQA when localization is missing. A study with usable `FINDINGS` can contribute to findings generation independently of its QBA coverage.

The owner approved the Q1 mapping. All new LoRA runs use the locked Q1
snapshot. Findings use the ordered views of the current study. QBA anatomy
targets bind each box to its exact image, while structured answers use the
preferred frontal view. [Mapping decision](mapping_decision.md) · [Manifest lock](configs/q1-manifest.json)

## What the experiment measures

Compare the fresh Q1 adapter with the unadapted base checkpoint on the same held-out patients and inputs. Use RadStrucVQA Logical F1 and Entity F1 for VQA, RadGraph F1 and CheXbert F1 for generated findings, and mIoU and Acc@IoU 0.5 for QBA anatomical boxes. The Q1 patient split targets 80% train, 10% validation, and 10% test. These results measure the effect of Q1 fine-tuning on its project split. The base model card lists MIMIC-CXR among its training sources, so describe the split as held out from Q1 fine-tuning. [Scoring procedure](HANDOFF.md#7-score-the-frozen-adapter-and-write-the-report) · [MedGemma training data](https://huggingface.co/google/medgemma-1.5-4b-it)

## How Q1 feeds Q2

Q2 takes the original image and a finding phrase to localize the corresponding abnormality with MS-CXR supervision. In the opacity example, the Q1 box marks the left lung base. The Q2 target is the expert-annotated abnormality box paired with the phrase. Q2 can use reference phrases to test localization and Q1-generated phrases to test the full **Analyze** workflow. Keep MS-CXR validation and test patients outside the Q1 cohort to protect those evaluations from exposure during Q1 fine-tuning. The choice between adapting the Q1 checkpoint and using a separate grounding model belongs to Q2. [MS-CXR annotations and splits](https://physionet.org/content/ms-cxr/1.1.0/)
