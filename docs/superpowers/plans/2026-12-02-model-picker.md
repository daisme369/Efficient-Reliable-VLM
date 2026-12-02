# Model Picker (M1 / B1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a reader choose M1 (default) or B1 for each Ask AI question, record the choice, and show which model answered.

**Architecture:**
- The backend keeps one `VlmClient` per configured model.
- The workspace's `capabilities.models` tells the screen which models exist.
- The ask command carries an optional `model` key that routes the call.
- Analyze always uses M1.

**Tech Stack:** FastAPI backend (`src/thorax_api`), Next.js web (`src/thorax-web`), Docker Compose deploy on EC2 with SSM.

**Spec:** `docs/superpowers/specs/2026-12-02-model-picker-design.md`

## Global Constraints

- Model keys are exactly `"m1"` and `"b1"`. The B1 option's label is exactly `B1 (short answers)` and M1's is `M1`.
- `capabilities.models` is `["m1", "b1"]` when B1 is configured, `["m1"]` with only M1, and `[]` in mock mode.
- An unknown or unconfigured `model` returns 422 `VALIDATION_ERROR`, the code `invalid()` already uses.
- Never fall back from B1 to M1. A failed B1 call fails the request.
- With only M1 configured, the picker is hidden and requests are unchanged.
- Both models share `THORAX_VLM_KEY`. B1 uses `THORAX_VLM_B1_URL` and `THORAX_VLM_B1_MODEL`. Calibration applies to M1 only.
- Commit only to branch `vietanh`. No new dependencies.

## Review Focus

1. **A retry of a B1 question:** `retry_of` resubmits `submitted_input`, so it keeps `model: "b1"`. Test: a retry routes to B1 again.
2. **`model: "m1"` sent explicitly:** it is accepted and behaves exactly like omitting it.
3. **Analyze with a `model` field:** it is refused by `fields()`, as an unexpected field. Test: Analyze with `model` gets 422.
4. **B1 chosen while B1 is not configured,** for example a stale browser tab after a config change: the request gets 422, not an M1 answer. Test: in the M1-only setup, `model: "b1"` gets 422.
5. **Mock mode:** `model` must not break the mock server's strict field check. Covered by Task 3's mock parser change.

---

### Task 1: Backend routing

**Files:**
- Modify: `src/thorax_api/vlm.py:106-112` (`from_env`)
- Modify: `src/thorax_api/app.py:502` (build clients)
- Modify: `src/thorax_api/reading.py`:
  - `__init__` at :184-190
  - capabilities at :390
  - `_run_vlm` at :534-538
  - `_command` at :964-967
  - the request start at :1018-1041
- Test: `tests/api/test_vlm.py`, class `RealModelReadingTests`

**Interfaces:**
- Produces:
  - `VlmClient.from_env(prefix: str = "") -> VlmClient | None`, which reads `THORAX_VLM_{prefix}URL`, `THORAX_VLM_KEY` and `THORAX_VLM_{prefix}MODEL`, with calibration only when `prefix == ""`.
  - `ReadingStore(..., extra_vlms: dict[str, VlmClient] | None = None)`.
  - Workspace JSON `capabilities.models: list[str]`.
  - Ask body optional `model: str`.
  - Request `provenance.model: "m1" | "b1"` for real ask and analyze. Analyze is always `"m1"`.

- [ ] **Step 1: Write the failing tests** in `RealModelReadingTests`. `setUp` already sets `readings.vlm`. For B1 add `self.app.state.readings.extra_vlms = {"b1": VlmClient(self.url, KEY, model="fake-b1")}`, the same fake server under a different served name.

```python
def test_reader_can_ask_b1_and_the_answer_says_so(self):
    self.app.state.readings.extra_vlms = {"b1": VlmClient(self.url, KEY, model="fake-b1")}
    analysis = self.submit({"operation": "analyze", "image_id": self.image["id"]})
    self.assertEqual(analysis["capabilities"]["models"], ["m1", "b1"])
    self.assertEqual(analysis["latest_ai_request"]["provenance"]["model"], "m1")
    request = self.submit({"operation": "ask", "image_id": self.image["id"], "question": "Is there a pleural effusion?", "model": "b1"})["latest_ai_request"]
    self.assertEqual((request["status"], request["provenance"]["model"]), ("succeeded", "b1"))
    last = self.doctor.get(f"/api/v1/sessions/{self.sid}/messages").json()["items"][-1]
    self.assertEqual(last["model_version"], "fake-b1")
    retry = ...  # a retry_of a failed B1 request (FailingClient on extra_vlms["b1"]) routes to B1 again: provenance.model == "b1"

def test_model_choice_is_validated(self):
    # M1 only: capabilities.models == ["m1"]; ask with "model": "b1" -> 422; ask with "model": "m1" -> 202;
    # analyze with "model": "m1" -> 422 (unexpected field)
```

- [ ] **Step 2: Run the tests and check that they fail.** Run `python -m pytest tests/api/test_vlm.py -q -k "b1 or model_choice"`. Expected: a KeyError on `models`, or a 422 for the unexpected field `model`.

- [ ] **Step 3: Implement.**
  - `_command`: let the ask command accept `model` as an allowed field, keep it as `string(body["model"], "Model", 1, 20)` when present, and validate it in `_submit` against `self._models()`. That returns `["m1", *extra_vlms]` when `self.vlm` is set, else `[]`; otherwise call `invalid("Choose an available model.")`.
  - `_run_vlm(request_id, operation, image_id, question, model)`: choose `self.extra_vlms[model]` when `model != "m1"`, else `self.vlm`.
  - Provenance: add `"model": data.get("model", "m1") if real else None`.
  - `app.py`: pass `extra_vlms={k: c for k, c in {"b1": VlmClient.from_env("B1_")}.items() if c}`.

- [ ] **Step 4: Run** `python -m pytest tests/api -q`. Expected: all pass. That was 147 before, plus the new tests.

- [ ] **Step 5: Commit** `feat(ai): choose M1 or B1 for Ask AI`.

### Task 2: Deploy configuration

**Files:**
- Modify: `docker/compose.yaml`, the api `environment`
- Modify: `docker/aws-deploy.sh:24-27`

**Interfaces:**
- Consumes: the env names from Task 1.

- [ ] **Step 1:** In compose, add `THORAX_VLM_B1_URL: ${THORAX_VLM_B1_URL:-}` and `THORAX_VLM_B1_MODEL: ${THORAX_VLM_B1_MODEL:-}`. In `aws-deploy.sh`, add `echo "THORAX_VLM_B1_URL=$(optional /thorax/vlm/b1-url)"` and the same for `/thorax/vlm/b1-model`.
- [ ] **Step 2: Verify.** Run `docker compose -f docker/compose.yaml config` with `THORAX_DOMAIN=x`, if Docker is available locally; otherwise `bash -n docker/aws-deploy.sh`. Expected: no error.
- [ ] **Step 3: Commit** `feat(deploy): optional B1 model settings`.

### Task 3: Web picker

**Files:**
- Modify: `src/thorax-web/lib/contracts.ts`: `Capabilities` gains `models?: string[]`; the ask variant of `AICommand` (line 178) gains `model?: string`
- Modify: `src/thorax-web/features/workspace/analysis-chat.tsx:146-150, 178-181`
- Modify: `src/thorax-web/lib/server/mock-clinical.ts:374-380`: add `'model'` to the ask `fields(...)` list and ignore its value
- Modify: `src/thorax-web/lib/i18n-vi.ts`: add `'Model': 'Mô hình'` (if missing) and `'B1 (short answers)': 'B1 (trả lời ngắn)'`

**Interfaces:**
- Consumes: `capabilities.models` and the ask `model` from Task 1.

- [ ] **Step 1: Implement.**
  - Add `const [model, setModel] = useState('m1')`.
  - When `(data.capabilities.models?.length ?? 0) > 1`, render `<label className="field">Model<select value={model} onChange=…>` with `<option value="m1">M1</option>` and `<option value="b1">B1 (short answers)</option>`, filtered to the models listed, inside `chat-actions` before the button.
  - In `send()`, add `...(model !== 'm1' ? { model } : {})`.
- [ ] **Step 2: Verify.** Run `npm run -s typecheck` and then `npx playwright test -c playwright.mock.config.ts`, both from `/D/Efficient-Reliable-VLM/src/thorax-web`, which is the upper-case drive path. Expected: typecheck is clean and 2 browser tests pass.
- [ ] **Step 3: Commit** `feat(thorax-web): model picker on Ask AI`.

### Task 4: Live rollout

AWS writes; explain first (help level HIGH).

- [ ] **Step 1:** Create the `String` parameters `/thorax/vlm/b1-url` = `https://capvietanh11--thorax-vllm-serve-b1.us-east.modal.run` and `/thorax/vlm/b1-model` = `medgemma-assistant-1cf49defec62`, in `ap-southeast-2` with `--profile thorax`.
- [ ] **Step 2:** Push `vietanh`, then redeploy with the SSM `bash /opt/thorax/docker/aws-deploy.sh`. Expected: Success, and all containers are healthy.
- [ ] **Step 3: Verify live.** As the doctor, open a study's workspace and check that the picker shows M1 and B1. With the GPU warmed, ask B1 one question. Expected: the answer shows `Model medgemma-assistant-1cf49defec62`. Then stop the GPU containers.
