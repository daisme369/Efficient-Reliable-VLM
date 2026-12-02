# Model picker for Ask AI: M1 or B1 (design)

Date: 2 Dec 2026. Approved in conversation ("add it") on the design below.

## Why

B1 now runs on Modal next to M1 (`serve_b1`, commit 38fd950). The user wants to choose, inside the app, which model answers a question, so the two can be compared live (demo 06/12/2026). M1 stays the main model.

## Goals

- In the Discussion panel, a doctor or resident picks **M1** (default) or **B1** before asking a question.
- Every saved answer shows which model gave it. The existing "Model <served name>" line already does this, because each model has its own served name.
- The audit trail records the choice: request provenance gains `model` ("m1" or "b1").

## Non-goals

- **Analyze stays on M1.** B1 was never trained to output boxes, and Analyze needs them.
- **Report drafting does not change.** It never calls a model.
- No admin screen for models; which models exist is deployment configuration.
- No side-by-side "ask both" button. That could come later.

## Anti-goals

- **Never silently fall back from B1 to M1.** If B1 is chosen and fails, the request fails, so the label never lies.
- **The picker is hidden when only M1 is configured.** Local development, mock mode and CI look exactly as they do today.

## Constraints

- B1's training config is lost (`config_verified: false`); the picker labels it "B1 (short answers)".
- Same API key as M1. B1 has its own URL and served name.
- AWS: two new optional Parameter Store values, `/thorax/vlm/b1-url` and `/thorax/vlm/b1-model`. This is an AWS write, explained before it runs.

## Approaches

1. **Chosen: a picker on Ask AI, with one client per model in the backend.** It is small, and nothing changes when B1 is absent.
2. Run every question through both models and show both answers. Rejected: it doubles GPU time and cost and clutters the discussion.
3. One vLLM server serving both adapters as LoRA. Rejected: M1 is served merged, the swap would be risky four days before the demo, and the gain is only one fewer container.

## Design

- **Backend configuration**
  - `VlmClient.from_env(prefix="")` reads `THORAX_VLM_{prefix}URL` and `THORAX_VLM_{prefix}MODEL`, and always the shared `THORAX_VLM_KEY`.
  - Calibration applies to M1 only.
  - `app.py` builds `{"m1": main, "b1": from_env("B1_")}` and leaves out any client that is not configured.
- **`ReadingStore`**
  - It keeps `vlm` (M1) and gains `extra_vlms` (B1).
  - `capabilities.models` lists the configured model keys in order: `["m1", "b1"]` with B1, `["m1"]` without it, `[]` in mock mode.
- **The ask command**
  - It accepts an optional `model`, which must be one of `capabilities.models`; any other value returns a 422 error.
  - Provenance records `model`, and `_run_vlm` calls the chosen client.
- **Deploy**
  - `compose.yaml` passes `THORAX_VLM_B1_URL` and `THORAX_VLM_B1_MODEL`.
  - `aws-deploy.sh` writes them from the optional Parameter Store values.
- **Web**
  - `Capabilities.models?: string[]`, and the ask command gains `model?: string`.
  - In `analysis-chat.tsx`, when `models` has more than one entry, a "Model" select sits next to "Add to discussion", with the options "M1" and "B1 (short answers)". The choice is sent with the question, and M1 is the default.
  - The mock server accepts the field and ignores it. Vietnamese strings are added.
- **Tests**
  - Backend tests check that:
    - the choice routes to the right client
    - an unknown model is refused
    - capabilities list the models
    - Analyze ignores the choice
  - The web side gets a typecheck and the existing mock browser tests.
