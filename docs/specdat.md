# SpecDat – quy trình có thể truy xuất

Cài từ thư mục mã nguồn bằng `python -m pip install .`. Với dự án mới, dùng
`specdat init my-project --integration codex`. Trong thư mục dự án chạy

```powershell
specdat workflow run specdat -i "spec=Thêm API tìm kiếm" -i scope=backend-only
specdat workflow resume <run-id>
```

Quy trình cố định gồm specify → review-spec → plan → review-plan → tasks → implement.
Hai bước duyệt yêu cầu quyết định của người dùng. Khi thay đổi yêu cầu hoặc phạm vi, hãy bắt đầu lượt mới.
Chỉ chạy workflow có ID specdat mới kích hoạt cơ chế này. Gọi riêng một skill không chạy toàn bộ quy trình.

## Phạm vi

Mặc định full. Với backend-only, engine so sánh nội dung thư mục frontend trước và sau khi gọi agent.
Với frontend-only, engine kiểm tra thư mục backend. Đổi cấu hình theo bố cục dự án trong
`.specify/specdat-scopes.json` trước khi chạy. Giá trị mặc định là

```json
{"frontend":["frontend","client","apps/web"],"backend":["backend","server","apps/api"]}
```

Đây là kiểm tra sau thay đổi. Engine dừng khi phát hiện sai phạm vi và không hoàn tác.
Các đường dẫn ngoài danh sách, liên kết tượng trưng, .git, node_modules, .venv, __pycache__
và quyền tệp không được kiểm tra. Thư mục dùng chung cần được phân định theo từng dự án.

## Kiểm thử và tiếp tục

Trong bước tasks, agent tạo bài kiểm thử trước khi triển khai và ghi danh sách trong
`.specify/workflows/runs/<run-id>/tests.json`. Dùng ít nhất hai ID riêng biệt.
Mỗi ID phải chỉ đến đúng một bài. Ví dụ với pytest đã cài cùng Python với CLI

```json
["tests/test_api.py::test_valid","tests/test_api.py::test_invalid"]
```

Với công cụ khác, chuẩn bị trước `.specify/specdat_runner.py`. Script nhận đúng một ID qua
sys.argv[1], chạy đúng bài đó và chỉ trả mã 0 khi bài đạt. Phải trả mã khác 0 cho ID lạ hoặc bài bị bỏ qua.
Chỉ chạy trong dự án đáng tin cậy. Mỗi lần gọi giới hạn 300 giây.

Engine trộn một lần, dành khoảng 20% (làm tròn gần nhất, tối thiểu một bài) cho lượt cuối.
Nếu có 10 bài và 4 trong 8 bài ban đầu lỗi, agent nhận ID lỗi và sửa mã, sau đó chạy lại đủ 8 bài.
Tối đa ba lượt sửa. Chỉ khi cả 8 đạt mới chạy 2 bài còn lại. Nếu nhóm cuối lỗi, engine dừng.
Sau khi xử lý thủ công, resume chạy lại hai nhóm theo thứ tự. Nhóm cuối đã lộ kết quả
sẽ không còn độc lập cho lần thử tiếp theo. Dùng lượt mới với bài mới nếu cần xác nhận độc lập.

Trong thư mục riêng của lượt chạy, state.json lưu tiến độ, scope.json lưu dấu vết phạm vi hẹp,
acceptance.json lưu danh sách, kết quả từng bài, lịch sử sửa và dấu kiểm tra tệp test pytest
hoặc script runner. Với runner riêng, dự án phải tự bảo vệ các tệp test phía sau runner.
Agent có quyền đọc cùng thư mục nên nhóm cuối không được cách ly bí mật.
Không đưa thư mục runs vào Git vì log có thể chứa dữ liệu dự án. Khi bị ngắt bằng Ctrl+C,
resume tiếp tục từ checkpoint đã lưu. Nếu tiến trình bị tắt cưỡng bức, trạng thái running
có thể cần kiểm tra thủ công.

## Chuyển dự án hiện có

CLI dùng specdat, lệnh agent dùng /specdat.* hoặc $specdat-* theo tích hợp.
Giữ thư mục .specify. Bản này không tự di chuyển workflow, biến môi trường, manifest
hoặc skill đã cài trước đây. Sao lưu phần tùy biến và so sánh với dự án khởi tạo mới trước khi cập nhật.
