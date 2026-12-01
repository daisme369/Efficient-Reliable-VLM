# Chuẩn bị dữ liệu và chạy MedGemma trên Vast.ai

Runbook này dành cho thành viên bắt đầu từ checkout mới. Dataset, manifest,
mapping, secrets, model cache và checkpoint nằm trên vùng lưu trữ riêng của
instance. Git chỉ chuyển mã và tài liệu.

Mọi lượt fine-tuning LoRA mới dùng chung manifest Q1 đã khóa. Chọn máy và tải dữ liệu theo hướng dẫn dưới đây, sau đó dùng [runbook Q1](Q1_EXECUTION.md) để xác minh manifest, chạy pilot, fine-tune và đánh giá.

Để đọc kết quả M1, xem [kiến trúc, phép ghép dữ liệu và cách đánh giá](#8-phân-tích-phương-pháp-m1).
Trong phân tích này, B1 chỉ dùng để chạy thử backbone và adapter.
Run Blackwell đã hoàn tất dùng objective M1 v2 gồm ba tác vụ. [Kết quả M1 v2](#9-kết-quả-fine-tuning-m1-v2-trên-blackwell)

## 1. Chọn instance và chuẩn bị quyền truy cập

- Dùng instance ID người dùng đã thuê, hoặc yêu cầu agent tìm offer theo GPU,
  RAM, VRAM, dung lượng đĩa và giá tối đa. Người thuê xác nhận offer nếu cần
  tạo instance mới. [Lệnh kiểm tra instance và tìm offer](../docker/RENTAL.md#vastai-account-and-model-preparation)
- Quyền PhysioNet thuộc về người truy cập và từng release. Nhóm đã xác nhận
  quyền truy cập các dataset dùng trong dự án. Dùng credential AWS được
  cấp cho các access point đó và giữ dữ liệu trên volume chỉ người được
  phép mới truy cập được. Đối chiếu điều kiện lưu trữ với DUA nếu chuyển sang
  môi trường khác. [PhysioNet FAQ](https://physionet.org/about/faqs/)
- Làm theo [Docker và Vast](../docker/RENTAL.md) để dựng image Linux amd64
  theo Dockerfile pin, cấp SSH key và chọn một H100, H200 hoặc RTX PRO 6000
  Blackwell đủ driver theo policy. Dùng image đúng digest và chế độ SSH.
  Tạo Dockerfile transport có AWS CLI bằng
  `python scripts/gpu/prepare_vast_image.py --output /absolute/private/Dockerfile.vast`,
  rồi trỏ `docker build --platform linux/amd64 -f` vào file đó, với checkout
  làm build context. Triển khai image qua registry đã được duyệt.
  Kiểm tra dung lượng volume trước khi tạo instance. Riêng JPEG cần khoảng
  612 GB; dự toán thêm chỗ cho các release phụ, kiểm tra và checkpoint.
  [Kết nối SSH trên Vast](https://docs.vast.ai/guides/instances/connect/ssh)
- Dùng đúng access point của từng release và inject AWS credential qua cơ
  chế bí mật được duyệt cho instance. Cấp riêng HF token có quyền đọc model
  để tải weight. Giữ các bí mật ngoài repo và tắt shell tracing.

Từ trang instance, dùng lệnh **SSH** của Vast. Mở shell của user
`researcher` (UID 10001) có quyền với volume private. Đặt `REPO_URL`
và `REPO_COMMIT` theo repo và commit đã review. Dùng quyền Git riêng
đã cấu hình cho user đó.

```bash
set -euo pipefail
umask 077
git clone "${REPO_URL:?set the repository URL}" /workspace/efficient-reliable-vlm
cd /workspace/efficient-reliable-vlm
git checkout --detach "${REPO_COMMIT:?set the reviewed commit}"
git rev-parse HEAD
export PYTHONPATH="$PWD/src"
export DATA=/private/project/data
export AWS_PAGER=
mkdir -p "$DATA"
df -h "$DATA"
aws --version
python --version
python -m pip check
python scripts/ci/check_gpu_environment.py --role train
```

Image đã cài requirements theo lock `requirements.txt`,
`requirements/gpu-runtime.txt` và `requirements/gpu-cu130.txt`. Nếu
`pip check` hoặc GPU preflight lỗi, kiểm tra lại image và offer trước
khi tải dữ liệu. Khi cần vừa train vừa đánh giá trên cùng một instance,
chọn RTX PRO 6000 Blackwell. H100 và H200 qua vai trò train, còn lệnh
`evaluate` yêu cầu một GPU được duyệt cho inference.

## 2. Tải dataset từ endpoint trong `.env`

Preset Q1 tải bốn release từ các endpoint trong `.env`. Script đọc S3 URI, access-point ARN và URI nằm trong lệnh AWS cũ. AWS CLI chạy trên instance.

| Biến | Release |
| --- | --- |
| MIMIC_CXR_JPG_S3_URI | MIMIC-CXR-JPG 2.1.0 |
| MIMIC_CXR_S3_URI | MIMIC-CXR 2.1.0, archive báo cáo |
| MIMIC_CXR_QBA_S3_URI | MIMIC-Ext-CXR-QBA 1.0.1, các object cần cho Q1 |
| MS_CXR_S3_URI | MS-CXR 1.1.0, tập dự trữ Q2 |

Cho JPEG, tải trực tiếp từ S3 vào volume của instance để tránh trung chuyển
qua máy cá nhân. Chạy với mặc định của AWS CLI trước. Nếu NIC và đĩa còn
dư tải, có thể thử tăng số request đồng thời trong profile AWS của phiên
này. Ví dụ cấu hình khởi điểm để đo, đơn vị là số request.

```bash
aws configure set s3.max_concurrent_requests 32 --profile "${AWS_PROFILE:-default}"
```

Đo tốc độ trên các lô mới có kích thước tương đương. Tính số byte tải thành
công chia cho thời gian, đồng thời theo dõi lỗi, retry và tải đĩa. Giữ mức
concurrency thấp nhất gần tốc độ tốt nhất. Tốc độ tối đa phụ thuộc host,
đường truyền và S3. Nếu đã có plan JPEG riêng của instance, có thể dùng
downloader giữ receipt với benchmark 16 rồi 32 workers theo
[quy trình downloader](../configs/MIMIC_DOWNLOADER_HANDOFF.md#phase-4--bounded-benchmark-after-the-approved-handoff).
Chỉ dùng một downloader cho cùng thư mục. [Cấu hình song song của AWS CLI](https://docs.aws.amazon.com/cli/latest/topic/s3-config.html)

Từ máy có `.env`, chạy lệnh sau với alias SSH đã cấu hình và xác minh
host key của instance. Nếu AWS đã được cấu hình trên instance, chỉ danh
sách endpoint của preset được chuyển qua SSH. Nếu cần dùng AWS credential
từ `.env` cục bộ, thêm `--forward-aws` để chuyển riêng nhóm biến AWS qua
stdin của SSH. Chế độ đó chỉ dành cho endpoint và credential được phép dùng
trên máy đã chọn.

```powershell
python scripts/gpu/vast_datasets.py check --run Q1 --env-file .env
python scripts/gpu/vast_datasets.py fetch --run Q1 --env-file .env --ssh vast-research --data-root /private/project/data
```

Nếu file endpoint đã có ở volume riêng trên instance, chạy trực tiếp.

```bash
python scripts/gpu/vast_datasets.py fetch --run Q1 \
  --env-file /private/project/secrets/aws.env --data-root "$DATA"
```

`missing_endpoints` chỉ liệt kê tên biến cần điền. Agent tiếp tục tải các
dataset có cấu hình, yêu cầu bổ sung đúng biến còn thiếu vào `.env`, rồi
chạy lại sau khi người dùng xác nhận. `access_denied` và `aws_credentials`
là lỗi đọc S3 cần kiểm tra ở đúng instance. Chạy lại lệnh sau khi mất mạng.
Chỉ sang manifest khi lệnh trả mã 0 và file qua kiểm tra dữ liệu theo preset.
Với release mới dùng
`--extra TÊN_BIẾN SLUG VERSION ĐƯỜNG_DẪN_TƯƠNG_ĐỐI`.
Giữ `LICENSE.txt` và `SHA256SUMS.txt` ở gốc release. Giữ split nguồn, gold và
danh sách images-to-avoid để xác định bệnh nhân holdout.
[AWS CLI sync](https://docs.aws.amazon.com/cli/latest/reference/s3/sync.html)
· [MS-CXR](https://physionet.org/content/ms-cxr/1.1.0/)
· [Chest ImaGenome](https://physionet.org/content/chest-imagenome/1.0.0/)
· [LLaVA-Rad](https://physionet.org/content/llava-rad-mimic-cxr-annotation/1.0.0/)

Xác minh checksum JPEG trước khi tạo catalog. Lỗi checksum đồng nghĩa với
download chưa đủ hoặc file cần tải lại. Nếu `sync` bỏ qua một file đã sai
checksum, tải lại đúng object bằng `aws s3 cp` và kiểm tra lại. Giữ log chi
tiết tại volume riêng.

```bash
mkdir -p "$DATA/qc"
(
  cd "$DATA/mimic-cxr-jpg/2.1.0"
  sha256sum -c --quiet --ignore-missing SHA256SUMS.txt
) >"$DATA/qc/mimic-jpg-sha256.log" 2>&1
```

## 3. Dùng manifest Q1 và chạy LoRA

Dùng lại snapshot Q1 chung nếu đã có trên volume. Nếu cần dựng trên host mới,
chạy builder và split audit trong [runbook Q1](Q1_EXECUTION.md). Cả bước
benchmark và train đều xác minh hash theo cấu hình chung trước khi nạp model.
Giữ manifest, split assignment, checkpoint và predictions trên volume riêng.

```bash
export CATALOG="$DATA/manifests/mimic-grounding-v1"
export BASE_NAME=b1-grounding-base-v1
export BASE="$DATA/prepared/$BASE_NAME"
export DRAFT="$DATA/rental/$BASE_NAME"
export BUNDLE="$DATA/prepared/grounding-context-v1-review"

python -m cxr_research catalog --data-root "$DATA" --output "$CATALOG" \
  --split-policy mimic-official
python scripts/gpu/setup_b1.py draft --data-root "$DATA" --catalog "$CATALOG" \
  --output "$DRAFT"
```

Điền các mục `UNRESOLVED` của `$DRAFT/catalog-preparation.json` bằng hồ sơ
thực tế: `access_review`, `sources.images.access/license`,
`sources.qa.access/license` và `sources.qa.derivation` (producer, method,
source_report_section, filters). Dùng release card [MIMIC-CXR-JPG](https://physionet.org/content/mimic-cxr-jpg/2.1.0/)
và [MIMIC VQA](https://physionet.org/content/mimic-ext-mimic-cxr-vqa/1.0.0/)
cùng hồ sơ của nhóm. Pipeline đã đặt AP/PA, chuẩn hóa Unicode, giữ nguyên
ý nghĩa đáp án và không xuất đáp án rỗng thành supervision.

```bash
python scripts/gpu/setup_b1.py prepare --spec "$DRAFT/catalog-preparation.json"
python scripts/gpu/prepare_grounding.py --data-root "$DATA" --catalog "$CATALOG" \
  --base-manifest-dir "$BASE" --output "$BUNDLE"
python scripts/gpu/prepare_grounding.py --data-root "$DATA" --catalog "$CATALOG" \
  --base-manifest-dir "$BASE" --output "$BUNDLE" --verify-only
```

Giữ cả `$BUNDLE` và index nội bộ
`$DATA/manifests/grounding-context-v1-review-grounding-index` để kiểm tra
lại. Nếu export chưa có `report.json`, giữ thư mục lỗi để kiểm tra riêng
và dùng tên `BUNDLE` mới khi chạy lại. Một gói đã xác minh có
`verification.json` với status `passed`.

## 4. Kiểm tra và fine-tune B1

- `manifest.jsonl` và `provenance.json` dùng schema B1. Chạy luồng
  [configure → preflight → train của B1](../configs/B1_PIPELINE.md#5-preflight-pilot-and-monitoring)
  sau khi reviewer duyệt protocol và checkpoint theo đúng hash.
- `mapping.sqlite` chứa `chest_imagenome_bbox` theo QA sample ID,
  `ms_cxr_phrase` theo ảnh/finding/phrase và `context_image` theo đúng
  ảnh. `context_study` chọn một ảnh AP/PA cho mỗi study. Tọa độ bbox là
  `xyxy` theo pixel ảnh gốc. Báo cáo được tham chiếu bằng byte range.
- Trainer B1 chỉ học đáp án. Lệnh M1 ở phần 7 đọc mapping và giữ bbox cùng
  Impression trong target huấn luyện. Giữ file dữ liệu, output và
  checkpoint ở volume private.

Kiểm tra `verification.json` của bundle đã qua và giữ `report.json`
cùng số mẫu theo split. Tạo config B1 answer-only với revision MedGemma
40 ký tự đã duyệt và Jira issue của run. Chạy `cache-model` với `HF_TOKEN`
của người đã chấp nhận điều khoản model. Lệnh chỉ tải weight theo revision.

```bash
export RUN_DRAFT="$DATA/rental/b1-grounding-answer-only-v1"
export HF_CACHE=/private/project/cache/hf
python scripts/gpu/setup_b1.py configure --prepared-dir "$BUNDLE" \
  --output "$RUN_DRAFT" --revision "${MEDGEMMA_REVISION:?set the model revision}" \
  --jira-issue "${JIRA_ISSUE:?set the run issue}"
python scripts/gpu/rental_access.py cache-model --config "$RUN_DRAFT/b1-local.json" --cache "$HF_CACHE"
```

Hoàn tất review trên `$RUN_DRAFT/protocol-b1-local.json` và export
`CXR_CONTAINER_IMAGE_ID` theo image thực tế. Chạy preflight. Lệnh kiểm tra
manifest và file ảnh, protocol, GPU, quyền ghi và model cache offline.

```bash
python scripts/gpu/bootstrap.py --config "$RUN_DRAFT/b1-local.json" --cache "$HF_CACHE"
```

Khi thấy `preflight_passed`, chạy pilot theo [B1 pipeline](../configs/B1_PIPELINE.md#5-preflight-pilot-and-monitoring)
trước full run. Sau khi pilot đạt và full run có protocol đã duyệt, chạy
trong phiên SSH bền hoặc dùng lệnh dưới đây. B1 nạp base MedGemma đã cache
và khởi tạo adapter mới, trừ khi đang khôi phục cùng một run.

```bash
export TRAIN_DIR="$DATA/runs/b1/$(basename "$RUN_DRAFT")"
nohup python -u scripts/gpu/bootstrap.py --config "$RUN_DRAFT/b1-local.json" \
  --cache "$HF_CACHE" --train >"$RUN_DRAFT/training.log" 2>&1 < /dev/null &
TRAIN_PID=$!
printf '%s\n' "$TRAIN_PID" >"$RUN_DRAFT/training.pid"
```

Khi `$TRAIN_DIR/run.json` xuất hiện, chạy monitor. Nếu tiến trình thoát
trước đó, đọc `$RUN_DRAFT/training.log` ở volume private.

```bash
python scripts/gpu/monitor_b1.py --run "$TRAIN_DIR" \
  --pid "$(cat "$RUN_DRAFT/training.pid")" --watch
```

Nếu SSH ngắt hoặc máy bị dừng giữa chừng, giữ nguyên các file và xem
[cách resume checkpoint B1](../configs/B1_PIPELINE.md#6-recovery-and-completion).

## 5. Đánh giá B1 trên validation

Dùng adapter đã xuất trong `$TRAIN_DIR/adapter` khi `run.json` báo
`complete`. Tạo một run ID đánh giá mới và giữ nguyên cấu hình khoa học
cùng dataset, manifest và đường dẫn đã bind. Nếu đánh giá trên instance
khác, giữ cùng đường dẫn private và điều kiện truy cập đã duyệt.

```bash
export EVAL_ID="$(basename "$RUN_DRAFT")-validation"
export EVAL_CONFIG="$RUN_DRAFT/b1-validation.json"
python - "$RUN_DRAFT/b1-local.json" "$EVAL_CONFIG" "$EVAL_ID" <<'PY'
import json
from pathlib import Path
import sys

source, output, run_id = sys.argv[1:]
config = json.loads(Path(source).read_text(encoding="utf-8"))
config["run_id"] = run_id
with Path(output).open("x", encoding="utf-8") as stream:
    json.dump(config, stream, indent=2)
PY
export HF_HOME="$HF_CACHE" HF_HUB_CACHE="$HF_CACHE/hub"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
python scripts/ci/check_gpu_environment.py --role inference
python -m cxr_research evaluate --config "$EVAL_CONFIG" --checkpoint "$TRAIN_DIR/adapter"
export EVAL_DIR="$DATA/runs/b1/$EVAL_ID"
```

`metrics.json` có normalized match và metric closed-ended trên validation.
Số đo thời gian hiện tại chỉ tính generation, batch 1, chưa warm-up.
Benchmark latency để báo cáo cần warm-up, lặp lại và ghi p50/p95 dưới cùng
điều kiện. Chỉ mở test với protocol cuối đã duyệt.

## 6. Kiểm tra và tải artifact về

Trên instance, sau khi train và validation báo `complete`, kiểm tra SHA-256
của adapter và từng checkpoint được giữ lại. Đóng gói run, config, protocol
và các báo cáo tổng hợp. Các bản dự đoán từng QA ở lại volume private.

```bash
export EXPORT_DIR=/private/project/exports
mkdir -p "$EXPORT_DIR"
python - "$TRAIN_DIR" "$EVAL_DIR" <<'PY'
import json
from pathlib import Path
import sys

from cxr_research.experiments.checkpoints import verify_artifacts

train, evaluation = map(Path, sys.argv[1:])
for run in (train, evaluation):
    if json.loads((run / "run.json").read_text(encoding="utf-8"))["status"] != "complete":
        raise SystemExit("Run is incomplete")
    if not (run / "metrics.json").is_file():
        raise SystemExit("Run metrics are missing")
verify_artifacts(train / "adapter")
for checkpoint in sorted(train.glob("checkpoint-*")):
    if checkpoint.is_dir():
        verify_artifacts(checkpoint)
print("Adapter, checkpoints and completed run records checked.")
PY
export ARCHIVE="$(basename "$RUN_DRAFT").tar"
tar -cf "$EXPORT_DIR/$ARCHIVE" --exclude="$(basename "$EVAL_DIR")/predictions.jsonl" \
  -C "$DATA/runs/b1" "$(basename "$TRAIN_DIR")" "$(basename "$EVAL_DIR")" \
  -C "$RUN_DRAFT" b1-local.json b1-validation.json protocol-b1-local.json \
  -C "$BUNDLE" provenance.json report.json verification.json
(
  cd "$EXPORT_DIR"
  sha256sum "$ARCHIVE" >"$ARCHIVE.sha256"
)
```

Trên máy nhận có vùng lưu trữ đã duyệt, đặt `ARCHIVE` cùng tên ở trên,
`VAST_SSH_PORT` và `VAST_SSH_TARGET` theo lệnh SSH của instance. Dùng Bash
có `scp`, `sha256sum` và `tar`, chẳng hạn WSL.

```bash
set -euo pipefail
umask 077
scp -P "$VAST_SSH_PORT" "$VAST_SSH_TARGET:/private/project/exports/$ARCHIVE" .
scp -P "$VAST_SSH_PORT" "$VAST_SSH_TARGET:/private/project/exports/$ARCHIVE.sha256" .
sha256sum -c "$ARCHIVE.sha256"
tar -tf "$ARCHIVE" >"$ARCHIVE.files"
```

Chỉ kết thúc thuê sau khi bản sao đã qua kiểm tra và danh sách file có
adapter, checkpoint cần giữ, config, protocol, identity và metrics.

## 7. Chạy M1 trên tập phát triển

### Tạo và duyệt config

Hoàn tất các bước 1–3. M1 khởi tạo LoRA mới từ cùng revision MedGemma với
B1. Dùng protocol và run ID riêng. `--resume` chỉ dành cho checkpoint
M1 có cùng mapping, manifest và config khoa học.

```bash
export RUN_DRAFT="$DATA/rental/m1-grounding-impression-v1"
export HF_CACHE=/private/project/cache/hf
python scripts/gpu/setup_b1.py configure --prepared-dir "$BUNDLE" \
  --output "$RUN_DRAFT" --revision "${MEDGEMMA_REVISION:?set the model revision}" \
  --jira-issue "${JIRA_ISSUE:?set the run issue}"
sha256sum "$BUNDLE/report.json"
```

Trong `$RUN_DRAFT/protocol-b1-local.json`, giữ fingerprint đã sinh, điền
các trường protocol chung, rồi thêm đối tượng `m1`. Điền SHA-256 của
`$BUNDLE/report.json`. Các trường còn lại cần giá trị thực từ reviewer
trước khi chuyển trạng thái protocol sang `approved`.

| Trường trong `m1` | Giá trị |
| --- | --- |
| `bundle_report_sha256` | Digest từ lệnh trên |
| `bbox_review` | Hồ sơ review nhãn và quyền dùng bbox |
| `impression_supervision_decision` | Quyết định dùng Impression làm target ảnh → báo cáo |
| `grounding_protocol` | Hồ sơ duyệt quy tắc chấm bbox và sử dụng MS-CXR |
| `target_risk` | Ngưỡng risk mục tiêu đã duyệt, số thực giữa 0 và 1 |
| `pilot` | `true` cho pilot, `false` cho full run |

### Kiểm tra và train

Export `CXR_CONTAINER_IMAGE_ID` theo image thực tế và cấp `HF_TOKEN`
để cache model nếu cache còn thiếu. Dùng config `b1-local.json` sinh ở trên
cho backbone và LoRA. Entry point riêng ghi `variant: M1` trong run record.

```bash
python scripts/gpu/rental_access.py cache-model --config "$RUN_DRAFT/b1-local.json" --cache "$HF_CACHE"
python scripts/gpu/run_m1.py validate --config "$RUN_DRAFT/b1-local.json" --cache "$HF_CACHE"
```

Kiểm tra số mẫu trong output `m1_preflight_passed`. Mỗi QA, grounding
Chest ImaGenome, nhóm phrase MS-CXR và Impression LLaVA-Rad là một mẫu
riêng trong luồng M1. Grounding Chest ImaGenome thêm một mẫu localization
cho QA đã có. Impression rỗng bị loại và được đếm. Bbox được lượng tử hóa
về lưới 0–1000 dựa trên kích thước ảnh gốc. Dùng `pilot: true` để giới
hạn mỗi tác vụ còn tối đa 8 mẫu train và 8 mẫu ở mỗi nhóm bệnh nhân
validation. Pilot vẫn kiểm tra toàn bộ bundle và checksum. Sau khi
pilot kiểm tra được token budget, VRAM và adapter reload, tạo config,
protocol và run ID mới với `pilot: false` để train đầy đủ.

```bash
export TRAIN_DIR="$DATA/runs/b1/$(basename "$RUN_DRAFT")"
nohup python -u scripts/gpu/run_m1.py train --config "$RUN_DRAFT/b1-local.json" \
  --cache "$HF_CACHE" >"$RUN_DRAFT/training.log" 2>&1 < /dev/null &
printf '%s\n' "$!" >"$RUN_DRAFT/training.pid"
```

Theo dõi `$TRAIN_DIR` với `monitor_b1.py` sau khi có `run.json`.
Khi cần khôi phục, dùng config có run ID mới và cùng fingerprint, rồi
thêm `--resume /absolute/private/path/to/checkpoint-N` vào lệnh train.

### Đánh giá và tải artifact

Tạo `$RUN_DRAFT/b1-validation.json` theo lệnh tạo config ở phần 5.
Giữ config và protocol đã bind, đổi run ID cho lượt đánh giá rồi chạy
lệnh M1 trên GPU qua vai trò inference.

```bash
export EVAL_ID="$(basename "$RUN_DRAFT")-validation"
export EVAL_DIR="$DATA/runs/b1/$EVAL_ID"
python scripts/gpu/run_m1.py evaluate --config "$RUN_DRAFT/b1-validation.json" \
  --cache "$HF_CACHE" --checkpoint "$TRAIN_DIR/adapter"
```

M1 chia bệnh nhân validation cố định thành nhóm chọn checkpoint, fit
calibration và báo cáo. Tín hiệu answer dùng xác suất token sinh đáp án.
Tín hiệu grounding dùng xác suất token của bbox hợp lệ do model sinh.
Risk được fit bằng logistic regression trên nhóm calibration, sau đó
áp ngưỡng abstain trên nhóm báo cáo. Bbox tham chiếu và báo cáo nguồn
chỉ dùng để chấm. Nếu thiếu hai lớp đúng/sai khi fit, metrics ghi rõ
calibration chưa đủ dữ liệu. Chỗ thiếu nhãn bbox không đưa vào mẫu số
grounding dương tính.

Đọc `$EVAL_DIR/metrics.json` để xem VQA, grounding theo nguồn, độ khớp
từ vựng của Impression, Brier, ECE, AURC, coverage, risk và latency
batch 1. Điểm report là lexical F1. Phần ablation đo ba cách dùng tín
hiệu trên cùng adapter. Kết quả là exploratory validation. So sánh
paper-facing còn cần các baseline B1/B2/B3 độc lập cùng cohort, review
nhãn và protocol benchmark đã khóa. Nếu không có câu MS-CXR validation
hoặc bbox silver đủ ở nhóm báo cáo, metric tương ứng ghi số mẫu và null.

Dùng phần 6 để xác minh và tải adapter, checkpoint, config, protocol,
`data_summary.json` và metrics về. Giữ bản sao private đã xác minh
trước khi kết thúc thuê.

## 8. Phân tích phương pháp M1

Phần này mô tả objective `m1_v1_vqa_region_phrase_impression` trong mã của checkout. Run thực tế ở mục 9 dùng `m1_v2_vqa_region_impression`, với VQA, region và Impression.

### M1 học gì từ mỗi ảnh?

M1 khởi tạo một adapter LoRA mới trên MedGemma 1.5 4B IT. Ảnh đi qua bộ xử lý ảnh của checkpoint, vision encoder và projector. Decoder nhận biểu diễn ảnh cùng câu hỏi hoặc chỉ thị tác vụ. Base BF16, vision encoder và projector được đóng băng. Chỉ adapter ở các phép chiếu attention và MLP của language model nhận gradient. Cấu hình mẫu dùng rank 16, alpha 32, dropout 0,05, learning rate 0,0002, batch 1 tích lũy 8 bước và 1 epoch. Khi đọc một run, lấy giá trị thực từ config gắn với adapter. [Kiến trúc package](../src/cxr_research/README.md) · [Nạp model và gắn LoRA](../src/cxr_research/models/medgemma.py) · [Cấu hình mẫu](../configs/medgemma_b1.json)

Mỗi hàng huấn luyện có một ảnh, một prompt và một target. Collator che prompt, token ảnh và padding khỏi loss. Cả bốn tác vụ dùng cùng cross-entropy cho token kế tiếp của assistant. Bbox là chuỗi JSON trên lưới 0–1000. IoU chỉ được tính khi đánh giá. [Dataset M1](../src/cxr_research/data/m1.py) · [Collator](../src/cxr_research/preprocessing/medgemma.py) · [Loss](../src/cxr_research/training/losses.py)

| Tác vụ | Khóa ghép và điều kiện giữ mẫu | Target mà M1 học |
| --- | --- | --- |
| VQA | Ghép `image_id` của QA với `dicom_id` MIMIC, đối chiếu bệnh nhân và study, giữ ảnh AP/PA và đáp án có nội dung. Split development theo MIMIC chính thức. | Đáp án nguồn. Danh sách nhiều đáp án được nối theo thứ tự nguồn. |
| VQA × Chest ImaGenome | Trên cùng ảnh, split VQA phải khớp split MIMIC và scene silver phải đủ điều kiện. Từ template và đáp án nguồn, lấy một cặp finding–vùng. Giữ tên vùng khớp chính xác sau chuẩn hóa, thuộc tính finding dương tính rõ ràng và bbox hợp lệ. Khóa cuối là `sample_id` của **câu hỏi**. | Thêm một mẫu hỏi vị trí cho QA đó. Box bao quanh cấu trúc giải phẫu mang finding. QA gốc vẫn là một mẫu trả lời. |
| MS-CXR | Ghép ảnh theo tên file, đối chiếu split và kích thước. Gom các annotation cùng ảnh, category và phrase. | Một phrase → danh sách box của finding. Đây là tác vụ localization riêng. |
| LLaVA-Rad | Đối chiếu đường dẫn ảnh, patient, study và phương pháp trích xuất. Giữ một bản ghi mỗi ảnh, sau đó một ảnh AP/PA mỗi study. Ưu tiên GPT-4, rồi PA khi cùng phương pháp, rồi thứ tự ID. | Một ảnh → trường `impression` có nội dung của báo cáo study. Model chỉ nhận ảnh và chỉ thị viết Impression ở đầu vào. |

Trainer ghép bốn tập mẫu. Vì vậy một QA có thể tham gia dù ảnh thiếu LLaVA-Rad, và một study có thể đóng góp Impression dù thiếu QA. Phép giao ba nguồn trả lời câu hỏi về **độ phủ trên cùng ảnh**. Số mẫu train bằng tổng số QA, region, phrase và Impression sau lọc. Holdout áp dụng cho toàn bộ bệnh nhân thuộc test của bất kỳ nguồn nào, gold Chest ImaGenome hoặc `images_to_avoid`. [Chỉ mục nguồn và holdout](../scripts/gpu/grounding/source_index.py) · [Quy tắc QA–vùng](../scripts/gpu/grounding/qa_regions.py) · [Xuất mapping](../scripts/gpu/grounding/export_review.py)

### Đo độ phủ của phép ghép

Catalog v4 ngày 19/10/2026 ghi nhận **377.391 QA** nối được ảnh và tham chiếu scene graph, với **356.457 QA train** và **2.705 QA validation** trong export development. Các số này có trước bộ lọc holdout mở rộng, phép ghép finding–vùng và lựa chọn Impression của M1. Dùng `report.json` của **bundle đang đánh giá** cho độ phủ mapping, rồi dùng `data_summary.json` của run cho số target sau lọc theo tác vụ và fold. [Snapshot catalog v4](../DATA_MANIFESTS.md)

Truy vấn sau chạy trên `$BUNDLE/mapping.sqlite` ở chế độ chỉ đọc. Mỗi QA được đếm đúng một lần. Nhóm có `has_box = 1` và `has_report_ref = 1` là giao của QA có bbox silver với bản ghi LLaVA-Rad trên đúng ảnh. Chia số QA trong nhóm đó cho tổng QA cùng split để ra độ phủ ba nguồn. Một ảnh hoặc bệnh nhân có thể xuất hiện ở nhiều nhóm vì các câu hỏi trên cùng ảnh có điều kiện grounding khác nhau.

```sql
SELECT i.split,
       b.sample_id IS NOT NULL AS has_box,
       c.image_id IS NOT NULL AS has_report_ref,
       COUNT(*) AS qa,
       COUNT(DISTINCT i.image_id) AS images,
       COUNT(DISTINCT i.patient_id) AS patients
FROM vqa AS v
JOIN images AS i ON i.image_id = v.image_id
LEFT JOIN chest_imagenome_bbox AS b ON b.sample_id = v.sample_id
LEFT JOIN context_image AS c ON c.image_id = v.image_id
GROUP BY i.split, has_box, has_report_ref
ORDER BY i.split, has_box, has_report_ref;
```

`has_report_ref` chỉ xác nhận có bản ghi trên ảnh. Để biết số Impression thực sự học, xem `splits.train.impression` và `exclusions.train_empty_impression` trong `data_summary.json`. Export chọn bản ghi trước khi loader đọc nội dung Impression. Nếu bản ưu tiên rỗng và một bản cùng study có nội dung, loader bỏ study đó. Để đo mức mất mẫu, đếm riêng số study có một bản thay thế hợp lệ trong dữ liệu development và ghi phương pháp trích xuất. Với study nhiều view, cần kiểm tra chi tiết trong target có quan sát được từ ảnh đã chọn hay không. [Luật chọn bản ghi](../scripts/gpu/grounding/export_review.py) · [Đọc Impression](../src/cxr_research/data/m1.py) · [Schema LLaVA-Rad](https://physionet.org/content/llava-rad-mimic-cxr-annotation/1.0.0/)

### Những yếu tố quyết định cách diễn giải kết quả

1. **Grounding silver đo định vị giải phẫu.** MIMIC-Ext dùng nhãn Chest ImaGenome để sinh QA. Hai nguồn vì thế có chung nguồn gốc nhãn. Với câu hỏi nêu sẵn “phổi trái”, một model có thể vẽ đúng box phổi trái ngay cả khi chưa nhận ra finding. Mã cho phép các chương trình 2, 8, 22 và 31 ở bước phân tích, nhưng chương trình 22 thiếu vùng tường minh nên không sinh ứng viên. Chỉ chấm silver trên QA có box, ghi cả tỷ lệ được gán box và tách câu hỏi có nêu vùng. Báo riêng IoU phrase MS-CXR. Để kiểm tra việc sử dụng ảnh, có thể giữ nguyên câu hỏi và so sánh đáp ứng khi che vùng liên quan với khi che vùng đối chứng cùng diện tích. [Luật ghép](../scripts/gpu/grounding/qa_regions.py) · [MIMIC-Ext VQA](https://physionet.org/content/mimic-ext-mimic-cxr-vqa/1.0.0/) · [Chest ImaGenome](https://physionet.org/content/chest-imagenome/1.0.0/) · [MS-CXR](https://physionet.org/content/ms-cxr/1.1.0/)

2. **Điểm grounding trong bộ ước lượng risk đo độ tự tin khi sinh tọa độ.** M1 sinh đáp án và bbox ở hai lượt riêng. Lượt bbox chỉ thấy ảnh và câu hỏi gốc. Do đó hai lượt có thể nhắc đến hai vị trí khác nhau mà cả hai vẫn tự tin. Cả hai tín hiệu dùng trung bình hình học xác suất token. Một box sai vị trí nhưng đúng định dạng vẫn có thể cho điểm cao, vì các token dấu ngoặc, dấu phẩy và chữ số đều tham gia. Prompt cho phép trả `[]`, nhưng target localization hiện chỉ có box dương tính. Danh sách rỗng và đầu ra sai định dạng cùng nhận tín hiệu 0. Trên các QA có nhãn, nên đối chiếu điểm bbox với IoU thực tế và đếm riêng box hợp lệ sai vị trí, `[]` và lỗi cú pháp. Giữ QA thiếu nhãn ở trạng thái chưa biết. [Sinh target](../src/cxr_research/data/m1.py) · [Tính confidence và risk](../src/cxr_research/evaluation/m1.py)

3. **Nhãn “đáp án đúng” trong calibration là exact match sau chuẩn hóa chữ hoa/thường và khoảng trắng.** Hai đáp án liệt kê cùng tập finding theo thứ tự khác nhau bị tính sai và đi vào nhãn huấn luyện của bộ ước lượng risk. Selectivity hiện gộp tất cả QA của fold, kể cả template ngoài primary. Mẫu config có `primary_template_ids = []`. Khi đánh giá câu liệt kê, nên chấm bổ sung theo tập đáp án cho đúng loại template và báo riêng quần thể primary đã duyệt. Lexical F1 của Impression cũng cần đọc riêng với độ đúng finding, phủ định và bên tổn thương. [Chuẩn hóa và chấm VQA](../src/cxr_research/metrics/vqa.py) · [Nhãn calibration](../src/cxr_research/evaluation/m1.py) · [Mẫu chính sách template](../configs/catalog-preparation.template.json)

4. **Tỷ trọng học phụ thuộc vào cả số mẫu và độ dài target.** Trainer hiện dùng chung loss theo token và chọn checkpoint theo `eval_loss` gộp trên fold `selection`. Một Impression dài đóng góp nhiều token hơn một câu “yes”. Để kiểm tra ích lợi của từng nguồn, nên ghi số mẫu, số token target và optimizer updates theo cấu hình. So sánh các biến thể M1 có/bỏ nhánh region hoặc Impression trên cùng bệnh nhân, với ngân sách cập nhật tương đương. [Trainer M1](../src/cxr_research/training/medgemma.py) · [Cách tính loss](../src/cxr_research/training/losses.py)

Trong M1, bệnh nhân validation được chia cố định thành ba fold. `selection` dùng chọn checkpoint, `calibration` dùng fit logistic regression và chọn ngưỡng, `report` dùng đo coverage và risk thực tế. Khi có metrics, so sánh `answer_signal`, `grounding_signal` và `joint` **trên cùng adapter và cùng bệnh nhân report**. Báo số QA và bệnh nhân, AURC, coverage tại ngưỡng đã khóa, risk thực tế và khoảng tin cậy bootstrap theo bệnh nhân. Phép so sánh này đo giá trị bổ sung của tín hiệu bbox khi abstain. Tác dụng của việc thêm dữ liệu grounding vào fine-tuning cần phép so sánh các biến thể huấn luyện ở mục 4. [Đánh giá M1](../src/cxr_research/evaluation/m1.py) · [Câu hỏi nghiên cứu](../DETAILED_ACTION_PLAN.md)

## 9. Kết quả fine-tuning M1 v2 trên Blackwell

Run `m1-v2-blackwell-max-throughput` hoàn tất một epoch trên 378.832 mẫu, với objective `m1_v2_vqa_region_impression`. Train loss trung bình là **0,9582**. Loss ở cuối epoch trên fold chọn checkpoint là **0,6213**, tính trên **652 QA và 439 Impression**. Fold này có **0 mẫu region**, nên bbox dự đoán sai hay đúng đều không được chấm trực tiếp trong con số 0,6213. Artifact ghi `operation=train` và dành phần chất lượng câu trả lời cho một lượt evaluate riêng. [Run](../artifacts/m1-v2-blackwell-max-throughput/run.json) · [Metrics](../artifacts/m1-v2-blackwell-max-throughput/metrics.json) · [Cỡ mẫu](../artifacts/m1-v2-blackwell-max-throughput/data_summary.json)

### Phân bố dữ liệu và ý nghĩa của phép ghép

| Tác vụ | Train | Tỷ lệ mẫu train | Validation | Selection | Calibration | Report |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| VQA | 252.946 | 66,77% | 1.998 | 652 | 733 | 613 |
| Chest ImaGenome region | 2.544 | 0,67% | 4 | 0 | 1 | 3 |
| LLaVA-Rad Impression | 123.342 | 32,56% | 1.083 | 439 | 339 | 305 |
| **Tổng mẫu tác vụ** | **378.832** | **100%** | **3.085** | **1.091** | **1.073** | **921** |

- **Ghép QA–region.** Tỷ số region/QA là 2.544/252.946 = **1,01%** ở train và 4/1.998 = **0,20%** ở validation. Đây là độ phủ theo số QA. Trên fold report, một trường hợp trong ba box làm tỷ lệ đạt IoU ≥ 0,5 thay đổi **33,3 điểm phần trăm**. Nên đọc từng trường hợp và xem số QA bị loại ở từng bước ghép, nhất là đối chiếu split, template, finding dương tính, vùng và bbox hợp lệ. Số tổng hợp chưa chỉ ra bước nào làm mất nhiều mẫu nhất. [Phân bố theo fold](../artifacts/m1-v2-blackwell-max-throughput/data_summary.json) · [Quy tắc ghép trong checkout](../scripts/gpu/grounding/qa_regions.py)
- **Impression.** Sau khi chọn bản ghi, 45.432/(123.342 + 45.432) = **26,92%** target ứng viên ở train và 394/(1.083 + 394) = **26,68%** ở validation bị loại vì rỗng. Tỷ lệ này chưa cho biết bao nhiêu study có bản trích xuất thay thế hợp lệ. Run lưu hash của mapping. Muốn biết chính xác số QA có cả box và bản ghi LLaVA-Rad trên đúng ảnh, cần đối chiếu bảng mapping v2 ứng với hash ấy. Ba số đếm tác vụ riêng lẻ cũng chưa cho biết tỷ trọng **token** mà mỗi nguồn đóng góp vào loss. [Tổng hợp và hash mapping](../artifacts/m1-v2-blackwell-max-throughput/data_summary.json)

### Diễn biến tối ưu và checkpoint

MedGemma 1.5 4B IT dùng BF16 và 29.802.496 tham số LoRA học được, rank 16, alpha 32, dropout 0,05. Run dùng seed 42, batch 21 × 4 bước tích lũy trên một GPU, tức batch hiệu dụng 84 và 4.510 bước optimizer. Learning rate khởi đầu 0,0002 và giảm tuyến tính. Trainer ghi **10,665 mẫu/giây**. Toàn tiến trình dùng **9,89 GPU-giờ** trên RTX PRO 6000 Blackwell Max-Q với VRAM cấp phát đỉnh **80,96 GiB**. Đây là tốc độ của cấu hình đã chạy. [Cấu hình và phần cứng](../artifacts/m1-v2-blackwell-max-throughput/run.json) · [Trạng thái Trainer](../artifacts/m1-v2-blackwell-max-throughput/progress.json)

Trung bình các giá trị train loss được log mỗi 10 bước giảm từ **1,092** (bước 10–500) xuống **0,961** (1.010–2.000) và **0,905** (4.010–4.510). Xu hướng cho thấy optimizer tiếp tục giảm loss hỗn hợp. Chỉ bước **4.510** có validation loss. Checkpoint 4.500 là mốc lưu phục hồi, không có điểm validation để xếp hạng. Trọng số adapter xuất ra có cùng SHA-256 với `checkpoint-4510/adapter_model.safetensors`. Một mốc validation và hai tập mẫu khác thành phần chưa đủ để xác định overfitting hay mức cải thiện riêng của từng tác vụ. [Lịch sử loss](../artifacts/m1-v2-blackwell-max-throughput/history.csv) · [Biểu đồ](../artifacts/m1-v2-blackwell-max-throughput/graphs/training.png) · [Trainer state ở bước cuối](../artifacts/m1-v2-blackwell-max-throughput/checkpoint-4510/trainer_state.json)

### Đánh giá tiếp trên adapter đã xuất

1. **VQA và Impression.** Fold report có 613 QA và 305 Impression để đánh giá sinh đầu ra. Với VQA, báo riêng câu đóng, mở và liệt kê. Với Impression, ngoài lexical F1, kiểm tra finding, phủ định và bên tổn thương trên cùng bộ dự đoán. Thư mục run hiện có loss khi cung cấp chuỗi đích cho model (teacher forcing). Chưa có accuracy, IoU hay điểm chất lượng báo cáo.
2. **Grounding và abstention.** Ba ca region ở fold report chỉ phù hợp để đọc từng ca. Cần một tập development có thêm bbox đã duyệt, tách bệnh nhân, để ước lượng chất lượng định vị. Riêng câu hỏi *điểm bbox có giúp dự báo đáp án sai hay không* có thể kiểm tra trên các QA có nhãn đáp án, kể cả khi thiếu box tham chiếu. Khi làm phép đo này, fit trên fold calibration, khóa ngưỡng rồi so sánh `answer_signal` với `joint` trên cùng 613 QA report, kèm AURC, coverage, risk thực tế và số bệnh nhân. Run training ghi `target_risk=null`. [Run record](../artifacts/m1-v2-blackwell-max-throughput/run.json)
3. **Đúng phiên bản evaluator.** Run ghi commit `27ad688` với `git_dirty=true` và container image ID để trống theo ngoại lệ đã ghi nhận. Checkout tại commit này dùng objective v1, yêu cầu phrase MS-CXR và từ chối trường cấu hình `m1_performance` của v2. Để tái lập evaluation, cần bản mã hoặc diff v2 và manifest/mapping đúng hash ghi trong adapter. SHA-256 của adapter và hai checkpoint đã khớp toàn bộ inventory đi kèm (8 + 12 + 12 file). [Identity của adapter](../artifacts/m1-v2-blackwell-max-throughput/adapter/model_identity.json) · [Objective của checkout](../src/cxr_research/data/m1.py) · [Parser cấu hình](../src/cxr_research/experiments/config.py)
