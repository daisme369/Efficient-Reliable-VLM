# Chuẩn bị dữ liệu và chạy MedGemma trên Vast.ai

Runbook này dành cho thành viên bắt đầu từ checkout mới. Dataset, manifest,
mapping, secrets, model cache và checkpoint nằm trên vùng lưu trữ riêng của
instance. Git chỉ chuyển mã và tài liệu.

Mọi lượt fine-tuning LoRA mới dùng chung manifest Q1 đã khóa. Chọn máy và tải dữ liệu theo hướng dẫn dưới đây, sau đó dùng [runbook Q1](Q1_EXECUTION.md) để xác minh manifest, chạy pilot, fine-tune và đánh giá.

## 1. Chọn instance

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

Kết quả B1/M1 cũ thuộc giao thức lịch sử. Xem
[tài liệu B1](../configs/B1_PIPELINE.md) và dùng chế độ validate/evaluate của
run_m1.py khi cần kiểm tra checkpoint M1 cũ.
