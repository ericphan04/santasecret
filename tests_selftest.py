#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test: dựng DB tạm, chạy toàn bộ luồng nghiệp vụ, kiểm tra ràng buộc chia tên."""
import io
import os
import random
import sys
import tempfile

TMP = os.path.join(tempfile.gettempdir(), "santadraw_selftest.db")
if os.path.exists(TMP):
    os.remove(TMP)
os.environ["SANTA_DB"] = TMP
os.environ["SANTA_UPLOADS"] = os.path.join(tempfile.gettempdir(), "santadraw_selftest_uploads")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as santa  # noqa: E402

santa.init_db()
client = santa.app.test_client()

failures = []


def check(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  {extra}" if extra else ""))
    if not cond:
        failures.append(name)


# ---------------------------------------------------------------- draw unit ---
print("\n[1] draw engine")
from app import DrawError, build_assignment

rng = random.Random(7)
ids = list(range(1, 9))
pairs = [(1, 2), (3, 4), (5, 6)]
for _ in range(300):
    a = build_assignment(ids, pairs, rng)
    assert sorted(a.keys()) == ids
    assert sorted(a.values()) == ids, "không phải song ánh"
    for g, r in a.items():
        assert g != r, "tự bốc mình"
        assert (g, r) not in pairs and (r, g) not in pairs, "rơi vào cặp loại trừ"
check("300 lần chia đều hợp lệ (song ánh, không tự bốc, không trùng cặp loại trừ)", True)

try:
    build_assignment([1, 2], [])
    check("chặn <3 người", False)
except DrawError:
    check("chặn <3 người", True)

try:
    build_assignment([1, 2, 3], [(1, 2)])
    check("không có nghiệm -> DrawError", False)
except DrawError:
    check("không có nghiệm -> DrawError", True)

# --------------------------------------------------------------- http flow ---
print("\n[2] luồng tạo party")
res = client.post("/create", data={
    "party_name": "Noel Test",
    "organizer_name": "Minh",
    "organizer_email": "minh@test.local",
    "budget": "200000",
    "currency": "VNĐ",
    "event_date": "2026-12-24",
    "p_name[]": ["Linh", "Đức", "Trang", "Hùng"],
    "p_email[]": ["linh@test.local", "duc@test.local", "", "hung@test.local"],
}, follow_redirects=False)
check("POST /create trả 302", res.status_code == 302, res.headers.get("Location", ""))
loc = res.headers["Location"]
admin_path = loc.replace("http://localhost", "")
party_token = admin_path.split("/party/")[1].split("?")[0]

res = client.get(f"/party/{party_token}")
check("trang admin render 200", res.status_code == 200)
check("admin thấy tên party", "Noel Test" in res.get_data(as_text=True))

with santa.app.app_context():
    party = santa.party_by_token(party_token)
    people = santa.participants_of(party["id"])
    check("đủ 5 người tham gia", len(people) == 5, f"got {len(people)}")
    ids = {p["name"]: p["id"] for p in people}

# ---------------------------------------------------------------- exclusion ---
res = client.post(f"/party/{party_token}/exclusions", data={"a": ids["Linh"], "b": ids["Đức"]},
                  follow_redirects=True)
check("thêm cặp loại trừ", "Đã loại trừ" in res.get_data(as_text=True))

res_no_email = client.post(f"/party/{party_token}/draw", follow_redirects=True)
check("chặn chia tên khi còn người thiếu email", "Chưa đủ email" in res_no_email.get_data(as_text=True))

res_upd = client.post(f"/party/{party_token}/participants/{ids['Trang']}/email",
                      data={"email": "trang@test.local"}, follow_redirects=True)
check("cập nhật email trực tiếp cho người thiếu mail", "Đã cập nhật email" in res_upd.get_data(as_text=True))

res = client.post(f"/party/{party_token}/draw", follow_redirects=True)
check("chia tên thành công khi đã đủ email", "Đã chia tên xong" in res.get_data(as_text=True))

with santa.app.app_context():
    party = santa.party_by_token(party_token)
    rows = santa.participants_of(party["id"])
    givers = {r["id"]: r["receiver_id"] for r in rows}
    check("mọi người đều có người được tặng", all(givers.values()))
    check("song ánh", sorted(givers.values()) == sorted(givers.keys()))
    check("không ai tự bốc mình", all(k != v for k, v in givers.items()))
    lin, duc = ids["Linh"], ids["Đức"]
    check("cặp loại trừ không rơi vào nhau",
          givers[lin] != duc and givers[duc] != lin)
    drawn_party = party

res = client.get(f"/party/{party_token}")
html = res.get_data(as_text=True)
check("admin hiện tab Số bí ẩn và không lộ bảng phân công tên người tặng",
      "Số bí ẩn" in html and "Bảng phân công" not in html)

# ---------------------------------------------------------------- email ui ---
res = client.get(f"/party/{party_token}/email")
check("trang soạn mail 200", res.status_code == 200)
body = res.get_data(as_text=True)
check("có placeholder trong UI", "{{ receiver_name }}" in body)

res = client.post(f"/party/{party_token}/email/preview",
                  data={"subject": "Test {{ giver_name }}", "body": "<p>{{ receiver_name }}</p>"})
data = res.get_json()
check("preview render placeholder",
      data["ok"] and data["subject"].startswith("Test ") and "<p>" in data["body"], str(data)[:120])

res = client.post(f"/party/{party_token}/email/save",
                  data={"subject": "Quà {{ party_name }}", "body": "<p>Chào {{ giver_name }}</p>"},
                  follow_redirects=True)
check("lưu template", "Đã lưu template mail" in res.get_data(as_text=True))

# ---------------------------------------------------------- participant page ---
with santa.app.app_context():
    party = santa.party_by_token(party_token)
    people = santa.participants_of(party["id"])
    me = people[1]
    santee = next(p for p in people if p["id"] == me["receiver_id"])

res = client.get(f"/p/{me['token']}")
html = res.get_data(as_text=True)
check("trang người chơi 200", res.status_code == 200)
check("trước khi công bố -> ẩn tên thật người nhận, hiện Người bí ẩn",
      f"Người bí ẩn #{me['gift_code']}" in html and f"Wishlist của {santee['name']}" not in html and f">{santee['name']}<" not in html)
check("không lộ bảng phân công của người khác", "Bảng phân công" not in html)

fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
res_no_gender = client.post(f"/p/{me['token']}/wishlist",
                            data={"title": "Quên giới tính", "url": "", "note": ""},
                            follow_redirects=True)
check("bắt buộc chọn giới tính khi thêm wishlist", "chọn giới tính" in res_no_gender.get_data(as_text=True))

client.post(f"/p/{me['token']}/wishlist",
            data={"gender": "Nữ", "title": "Sách", "url": "https://example.com", "note": "bìa cứng",
                  "image": (io.BytesIO(fake_png), "gift.png")},
            content_type="multipart/form-data",
            follow_redirects=True)
client.post(f"/p/{me['token']}/wishlist", data={"gender": "Nữ", "title": "Bad", "url": "javascript:alert(1)", "note": ""},
            follow_redirects=True)
client.post(f"/p/{me['token']}/wishlist",
            data={"gender": "Nữ", "title": "BadImg", "url": "", "note": "",
                  "image": (io.BytesIO(b"not-an-image"), "evil.png")},
            content_type="multipart/form-data",
            follow_redirects=True)
with santa.app.app_context():
    items = santa.db().execute("SELECT * FROM wishlist_items WHERE participant_id=?", (me["id"],)).fetchall()
check("thêm wishlist item + ảnh hợp lệ & chặn URL/ảnh giả",
      len(items) == 1 and items[0]["title"] == "Sách" and items[0]["image_path"].endswith(".png"))
item = items[0]
res_img = client.get(f"/uploads/{item['image_path']}")
check("serve ảnh wishlist 200", res_img.status_code == 200 and res_img.data.startswith(b"\x89PNG"))

# Test tối đa 3 món wishlist
client.post(f"/p/{me['token']}/wishlist", data={"title": "Món 2", "url": "", "note": ""})
client.post(f"/p/{me['token']}/wishlist", data={"title": "Món 3", "url": "", "note": ""})
res_4th = client.post(f"/p/{me['token']}/wishlist", data={"title": "Món 4", "url": "", "note": ""}, follow_redirects=True)
with santa.app.app_context():
    cnt_wish = santa.db().execute("SELECT COUNT(*) c FROM wishlist_items WHERE participant_id=?", (me["id"],)).fetchone()["c"]
check("giới hạn tối đa 3 món wishlist", cnt_wish == 3 and "tối đa 3 món" in res_4th.get_data(as_text=True))

client.post(f"/p/{me['token']}/note", data={"note": "Thích màu xanh"}, follow_redirects=True)
with santa.app.app_context():
    st = santa.party_stats(santa.party_by_token(party_token))
check("party_stats đếm đúng người đã có wishlist", st["with_wishlist"] == 1 and st["no_wishlist"] == 4)
res = client.get(f"/wish/{me['wishlist_slug']}")
check("wishlist công khai 200 + hiện note", res.status_code == 200 and "Sách" in res.get_data(as_text=True) and "Thích màu xanh" in res.get_data(as_text=True))

res_self = client.post(f"/p/{me['token']}/claim/{item['id']}")
check("chặn tự tick wishlist của chính mình -> 403", res_self.status_code == 403)

with santa.app.app_context():
    giver_of_me = next(p for p in santa.participants_of(party["id"]) if p["receiver_id"] == me["id"])

client.post(f"/p/{giver_of_me['token']}/claim/{item['id']}", follow_redirects=True)
with santa.app.app_context():
    item2 = santa.db().execute("SELECT * FROM wishlist_items WHERE id=?", (item["id"],)).fetchone()
check("người tặng tick đã mua", item2["claimed_by"] == giver_of_me["id"])

client.post(f"/p/{giver_of_me['token']}/claim/{item['id']}", follow_redirects=True)
with santa.app.app_context():
    item3 = santa.db().execute("SELECT * FROM wishlist_items WHERE id=?", (item["id"],)).fetchone()
check("người tặng bỏ tick đã mua", item3["claimed_by"] is None)

# ------------------------------------------------------ mystery code + start ---
with santa.app.app_context():
    g_row = santa.db().execute("SELECT gift_code FROM participants WHERE id=?", (giver_of_me["id"],)).fetchone()
    auto_code = g_row["gift_code"]
check("hệ thống tự cấp số bí ẩn khi chia tên", bool(auto_code))

res_ready = client.post(f"/p/{giver_of_me['token']}/gift-ready", follow_redirects=True)
check("người tặng xác nhận đã gói quà", f"#{auto_code}" in res_ready.get_data(as_text=True))

res_adm_codes = client.get(f"/party/{party_token}")
adm_html = res_adm_codes.get_data(as_text=True)
check("admin thấy số bí ẩn của người nhận để đọc tên", f"#{auto_code}" in adm_html and me["name"] in adm_html)

# Test chế độ Random (món gì cũng được -> giới tính + màu sắc) trước khi bắt đầu trò chơi
res_surp_bad = client.post(f"/p/{santee['token']}/surprise", data={"gender": "Nam", "fav_color": ""}, follow_redirects=True)
check("chế độ random bắt buộc nhập màu sắc", "màu sắc" in res_surp_bad.get_data(as_text=True))

res_surp = client.post(f"/p/{santee['token']}/surprise",
                       data={"gender": "Nam", "fav_color": "Xanh rêu", "note": "thích đồ thực tế"},
                       follow_redirects=True)
check("bật chế độ Random (món gì cũng được)", "Xanh rêu" in res_surp.get_data(as_text=True))

res_giver_sees_surp = client.get(f"/p/{me['token']}")
g_html = res_giver_sees_surp.get_data(as_text=True)
check("người tặng thấy chế độ Random + giới tính + màu sắc của người bí ẩn",
      "Món gì cũng được" in g_html and "Xanh rêu" in g_html and "Nam" in g_html)

client.post(f"/party/{party_token}/start-game", follow_redirects=True)
res_me_started = client.get(f"/p/{me['token']}")
me_started_html = res_me_started.get_data(as_text=True)
check("sau khi bắt đầu trò chơi -> người nhận thấy số bí ẩn và vẫn giữ kín tên người mình tặng chờ Host đọc tên",
      f"#{auto_code}" in me_started_html and "TRÒ CHƠI ĐÃ BẮT ĐẦU" in me_started_html and f">{santee['name']}<" not in me_started_html)

res_locked = client.post(f"/p/{me['token']}/note", data={"note": "sửa sau khi bắt đầu"}, follow_redirects=True)
check("sau khi bắt đầu trò chơi -> khoá chỉnh sửa thông tin", "đã được khoá" in res_locked.get_data(as_text=True))

# ----------------------------------------------------------- stale draw + tpl ---
client.post(f"/party/{party_token}/participants", data={"name": "ThêmMới", "email": ""})
with santa.app.app_context():
    party = santa.party_by_token(party_token)
    people_after = santa.participants_of(party["id"])
check("thêm người sau khi chia -> xoá sạch receiver_id",
      party["drawn"] == 0 and all(p["receiver_id"] is None for p in people_after))
res_stale = client.get(f"/p/{me['token']}")
check("trang người chơi không hiện kết quả cũ khi chưa chia lại",
      "Chưa chia tên" in res_stale.get_data(as_text=True))

client.post(f"/party/{party_token}/email/save", data={"subject": "{{ broken", "body": "<p>ok</p>"})
res_broken_em = client.get(f"/party/{party_token}/email")
check("template lỗi cú pháp không làm 500 trang email", res_broken_em.status_code == 200)
res_broken_test = client.post(f"/party/{party_token}/email/test",
                              data={"to_email": "a@b.co", "subject": "{{ broken", "body": "x"},
                              follow_redirects=True)
check("email/test với template lỗi không 500", res_broken_test.status_code == 200)

# -------------------------------------------------------------------- join ---
with santa.app.app_context():
    party = santa.party_by_token(party_token)
    conn = santa.db()
    conn.execute("UPDATE parties SET join_open=0 WHERE id=?", (party["id"],))
    conn.commit()
res = client.get(f"/join/{party_token}")
check("join đóng -> 403", res.status_code == 403)

with santa.app.app_context():
    party = santa.party_by_token(party_token)
    conn = santa.db()
    conn.execute("UPDATE parties SET join_open=1, drawn=0 WHERE id=?", (party["id"],))
    conn.commit()

res_dup = client.post(f"/join/{party_token}", data={"name": "Minh", "email": ""}, follow_redirects=False)
check("join trùng tên bị chặn (không lộ /p/<token>)",
      res_dup.status_code == 302 and f"/join/{party_token}" in res_dup.headers["Location"])

res = client.post(f"/join/{party_token}", data={"name": "Khách", "email": "khach@test.local"},
                  follow_redirects=False)
check("join mở -> 302 tới trang cá nhân", res.status_code == 302 and "/p/" in res.headers["Location"])

# ---------------------------------------------------------------- settings ---
res = client.get("/settings")
check("settings khoá khi chưa đăng nhập", "Cần mật khẩu" in res.get_data(as_text=True))
res = client.post("/settings/login", data={"passcode": "santa2025"}, follow_redirects=True)
check("đăng nhập settings", "SMTP" in res.get_data(as_text=True))

# ------------------------------------------------------------------ broken ---
sample_csv = ",STT,Tên hiển thị,Email (Gmail),Ghi chú\n,1,Trung Hiếu,hieu@gmail.com ,thích sách\n,2,Hải Đăng,,\n"
parsed = santa.parse_sheet_csv(sample_csv)
check("parse_sheet_csv đọc đúng tên/email/ghi chú",
      len(parsed) == 2 and parsed[0] == ("Trung Hiếu", "hieu@gmail.com", "thích sách") and parsed[1] == ("Hải Đăng", "", ""))

res_ms = client.get(f"/party/{party_token}/mail-status")
check("endpoint /mail-status trả JSON hợp lệ", res_ms.status_code == 200 and "has_job" in res_ms.get_json())

res = client.get("/party/khong-ton-tai")
check("token sai -> 404", res.status_code == 404)
res = client.get("/health")
check("/health ok", res.get_json()["ok"] is True)

print("\n" + ("TẤT CẢ PASS" if not failures else f"{len(failures)} FAIL: {failures}"))
sys.exit(1 if failures else 0)
