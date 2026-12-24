# SantaDraw — Secret Santa Organizer

Web tự chạy để bốc thăm Secret Santa cho bạn bè / gia đình / công ty.
Dựng lại theo đúng luồng nghiệp vụ của các site kiểu *secretsantaorganizer.com*
(party → participants → exclusions → draw → email), nhưng giao diện viết lại
hoàn toàn và **nội dung mail sửa được ngay trong web**.

Flask + SQLite + HTML/CSS/JS thuần. Không build step, không Docker, không CDN,
không tài khoản. Chạy là có web.

---

## 1. Chạy

```bat
pip install -r requirements.txt
python app.py
```

Hoặc bấm `run.bat`.

Mở http://127.0.0.1:5000

Muốn cho máy khác trong LAN vào (bạn bè tự thêm tên bằng link):

```bat
set SANTA_HOST=0.0.0.0
set SANTA_PORT=5000
python app.py
```

(nhớ mở firewall cho port 5000; link mời sẽ dùng IP LAN của máy bạn)

---

## 2. Gửi Gmail

Gmail chặn mật khẩu thường. Phải dùng **App Password**:

1. Bật xác minh 2 bước cho tài khoản Google.
2. Vào https://myaccount.google.com/apppasswords → tạo app "Mail" → nhận 16 ký tự.
3. Trong web: bấm `⚙` (xuất hiện sau khi mở khoá Cài đặt) → nhập:
   - SMTP host: `smtp.gmail.com`
   - Port: `587`, bảo mật `STARTTLS` (hoặc `465` + `SSL`)
   - Gmail: `ten@gmail.com`
   - App Password: 16 ký tự vừa tạo (bỏ dấu cách)
4. Bấm **Gửi mail test** để chắc chắn ra hộp thư.

Mật khẩu mở trang Cài đặt mặc định: **`santa2025`**
(đổi trong trang Cài đặt, hoặc đặt biến môi trường `SANTA_PASSCODE` trước lần chạy đầu).

---

## 3. Luồng dùng

| Bước | Ở đâu | Việc |
|---|---|---|
| 1 | `/create` | Nhập người tổ chức + danh sách người chơi (tay hoặc dán CSV), đặt tên party, ngân sách, ngày |
| 2 | `/party/<token>` | Thêm/xoá người, đặt cặp **loại trừ**, bật/tắt vào bằng link, sửa cấu hình |
| 3 | nút **Chia tên** | Bốc thăm, xem bảng phân công (chỉ trang này thấy hết) |
| 4 | tab **Email** | Sửa tiêu đề + nội dung, xem trước, gửi test, rồi gửi thật |
| 5 | `/p/<token>` | Mỗi người: thấy người mình tặng, sửa wishlist, tick "đã mua" |
| 6 | `/wish/<slug>` | Link wishlist công khai — chia sẻ được, không lộ ai tặng ai |

Link quản lý party (`/party/<token>`) là **chìa khoá** — ai có link đều điều khiển
được. Đừng dán vào group chat; chỉ gửi link `/join/<token>` cho người chơi.

---

## 4. Sửa nội dung mail (phần bạn cần)

Template nằm trong DB, sửa trực tiếp ở tab **Email** của từng party.
Hai ô: **Tiêu đề** và **Nội dung** (nhận HTML đầy đủ — bảng, màu, nút).

Biến chèn được (bấm nút trong sidebar để chèn đúng chỗ con trỏ):

| Biến | Nội dung |
|---|---|
| `{{ giver_name }}` | Tên người nhận mail (người đi tặng) |
| `{{ receiver_name }}` | Tên người họ phải tặng |
| `{{ party_name }}` | Tên party |
| `{{ organizer_name }}` | Tên host |
| `{{ budget_line }}` | Câu ngân sách, tự ghép từ cấu hình party |
| `{{ event_date_line }}` | Câu ngày trao quà |
| `{{ wishlist_url }}` | Link wishlist người được tặng |
| `{{ personal_url }}` | Link trang cá nhân người nhận |
| `{{ party_url }}` | Link quản lý party |
| `{{ year }}`, `{{ app_title }}` | Năm / tên app |

Sửa xong bấm **Lưu template**. Ô xem trước bên phải render đúng HTML sẽ gửi.
Nút **Gửi test** gửi bản đang gõ tới mail của bạn trước khi bắn cho cả hội.

Muốn đổi template mặc định cho party mới: sửa `DEFAULT_SETTINGS["email_subject"]`
và `DEFAULT_SETTINGS["email_body"]` trong `app.py`.

---

## 5. Thuật toán chia tên

`build_assignment()` — tìm **derangement có ràng buộc**:

- mỗi người tặng đúng 1 người, mỗi người nhận đúng 1 quà (song ánh),
- không ai bốc chính mình,
- cặp trong danh sách loại trừ bị chặn **hai chiều**,
- backtracking + MRV (chọn người ít lựa chọn nhất trước) + xáo ngẫu nhiên
  bằng `random.SystemRandom()`, nên kết quả không đoán được và không bị kẹt
  như cách "shuffle rồi sửa tay",
- không có nghiệm → báo lỗi rõ ràng thay vì trả kết quả sai.

Test: `python tests_selftest.py` — chạy 300 lần chia, kiểm tra song ánh,
không tự bốc, không rơi vào cặp loại trừ; kiểm tra toàn bộ luồng HTTP
(tạo party → loại trừ → chia → gửi mail preview → wishlist → join → settings).

---

## 6. Cấu trúc

```
secret-santa/
├─ app.py                 # toàn bộ backend (~700 dòng, đọc từ trên xuống là hiểu)
├─ templates/             # base, index, create, admin, email, participant, wishlist, join, settings, 404
├─ static/
│  ├─ style.css           # theme dark aurora, không framework
│  └─ app.js              # tuyết rơi, tab, copy link, toast
├─ tests_selftest.py      # self-test
├─ requirements.txt
├─ run.bat
└─ santa.db               # SQLite, tự tạo lần chạy đầu
```

### Route

```
GET  /                          landing
GET  /create  POST /create      tạo party
GET  /party/<token>             dashboard (người chơi, loại trừ, cấu hình, phân công)
POST /party/<token>/draw        chia tên
POST /party/<token>/reset       xoá kết quả
POST /party/<token>/exclusions  thêm/xoá cặp loại trừ
GET  /party/<token>/email       soạn mail
POST /party/<token>/email/save|preview|send|test
GET  /join/<token>  POST ...    người chơi tự tham gia
GET  /p/<token>                 trang riêng của người chơi
GET  /wish/<slug>               wishlist công khai
GET  /settings  POST ...        SMTP + mật khẩu
GET  /health                    health check
```

---

## 7. Ghi chú

- **App Password lưu plaintext** trong `santa.db`. Đây là app chạy local; đừng
  đem deploy lên server công khai khi chưa thêm auth đầy đủ.
- Đổi theme: toàn bộ màu nằm ở `:root` trong `static/style.css`.
- Xoá `santa.db` là reset sạch (mất hết party + cấu hình SMTP).
- Muốn đổi tên app: `APP_TITLE` trong `app.py`.
- Số người không giới hạn; 3 là tối thiểu.
