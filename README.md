<div align="center">
  <img src="./dashboard/static/assets/neuraselfbanner.png" alt="NeuraSelf Banner">

  <br/>
  <br/>

  <img src="https://img.shields.io/badge/NeuraSelf-Advanced_OwO_Automation-red?style=for-the-badge&logo=discord&logoColor=white" />
  <img src="https://img.shields.io/badge/Python-3.10+-blue?style=for-the-badge&logo=python&logoColor=white" />
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20Termux-success?style=for-the-badge" />

</div>

---

> [!CAUTION]
> **Cảnh báo trách nhiệm:** Việc sử dụng self-bot vi phạm Điều khoản Dịch vụ (ToS) của Discord và quy định của OwO Bot. Chỉ nên sử dụng trong server riêng tư, tự chịu mọi rủi ro và tuyệt đối không khoe hoặc chia sẻ thông tin rằng bạn đang dùng tool tự động.

---

## 1. Giới thiệu tổng quan & Tính năng nổi bật

**NeuraSelf** là công cụ tự động hóa OwO Bot viết bằng Python, đi kèm **Web Dashboard** trực quan tại `http://localhost:8000` giúp theo dõi thống kê và chỉnh cấu hình theo thời gian thực.

Phiên bản hiện tại nổi bật với **3 nâng cấp lớn**:

1. **Multi-Account nâng cao (Chạy nhiều tài khoản an toàn):**
   - Khởi động tài khoản **theo từng sóng** (`wave_size`, `wave_delay`, `stagger_delay`) và giãn cách lệnh gửi đầu tiên (`first_send_stagger`) để tránh spam đăng nhập hàng loạt.
   - **Cô lập hoàn toàn** trạng thái tạm dừng (`pause_owners`), thống kê (`account_stats`), cấu hình riêng từng tài khoản (`config/settings_<user_id>.json`) và proxy gán riêng cho từng nick.
2. **AutoVote Top.gg thuần HTTP (Không mở Chrome):**
   - Thực hiện quy trình vote Top.gg hoàn toàn qua HTTP với `curl_cffi` (giả lập TLS trình duyệt), không tốn RAM mở Chrome/Selenium.
   - Tự động xoay phiên proxy (sticky-session) khi gặp thử thách Cloudflare và giải Turnstile tự động qua **YesCaptcha**, **Captchaly** hoặc **CapSolver**.
   - Lưu lịch sử cooldown bền vững vào SQLite (`data/neura_history.db`) để tránh vote trùng khi khởi động lại bot.
3. **AutoJoin Giveaway OwO Bot:**
   - Lắng nghe trực tiếp các kênh giveaway trong **OwO Bot Main Server** (hoặc các kênh bạn chỉ định).
   - Có độ trễ ngẫu nhiên (`join_delay` jitter) trước khi bấm nút tham gia, tự động quét bù tin nhắn mới bị lỡ (`backfill_limit`) khi bot vừa bật, và **chống tham gia trùng** bằng SQLite.

Ngoài ra còn đầy đủ các module quen thuộc: `hunt`/`battle`/`owo`, tự động dùng `gems`, `huntbot`, `quest`, `rpp`, `curse`/`pray`, `gambling` (kèm stop-loss/take-profit), chống captcha bằng AI ONNX + 4 dịch vụ giải web captcha, và hỗ trợ Termux trên Android.

---

## 2. Yêu cầu hệ thống

- **Hệ điều hành:** Windows 10/11, Linux (Ubuntu/Debian/Arch/...), macOS hoặc Android (Termux).
- **Python:** Phiên bản **3.10 trở lên** (khuyên dùng Python 3.10 hoặc 3.11; khi cài trên Windows nhớ tích chọn **Add Python to PATH**).
- **Git:** Đã cài `git` (script cài 1 chạm sẽ tự hỗ trợ kiểm tra/cài đặt nếu thiếu).
- **Kết nối mạng:** Ổn định; nếu chạy nhiều tài khoản nên chuẩn bị proxy riêng (`HTTP`/`HTTPS`/`SOCKS5`).

---

## 3. Hướng dẫn cài đặt từng bước (Quick Start)

### Cách 1: Chạy 1 chạm (Khuyên dùng cho người mới)

Nếu bạn đã tải/clone thư mục dự án về máy, chỉ cần chạy script cài đặt ngay trong thư mục gốc của NeuraSelf:

- **Trên Windows:**
  Nhấp đúp vào file `install_neuraself.bat` hoặc mở Terminal/PowerShell tại thư mục dự án và chạy:
  ```bat
  install_neuraself.bat
  ```
- **Trên Linux / macOS / Termux:**
  ```bash
  chmod +x install_neuraself.sh
  ./install_neuraself.sh
  ```

Script sẽ tự kiểm tra Python 3.10+, Git, tạo các file cấu hình mặc định trong `config/` và cài đủ thư viện từ `requirements.txt`.

> [!TIP]
> **Dành riêng cho Android (Termux):** Hãy cài ứng dụng **Termux** và **Termux:API** từ F-Droid/GitHub và cấp quyền thông báo để nhận cảnh báo captcha (rung/toast) trên điện thoại.

### Cách 2: Cài thủ công bằng `pip`

```bash
# 1. Cài đặt toàn bộ thư viện cần thiết
pip install -r requirements.txt

# 2. (Tùy chọn) Kiểm tra môi trường & thêm tài khoản bằng trình hướng dẫn
python neura_setup.py --quick

# 3. Khởi chạy NeuraSelf
python neura.py
```

---

## 4. Hướng dẫn cấu hình cho người mới

Sau khi cài đặt xong (hoặc chạy `python neura_setup.py --quick`), thư mục `config/` sẽ chứa các file JSON dưới đây. Bạn có thể sửa trực tiếp bằng Notepad / VS Code hoặc chỉnh qua Web Dashboard.

### A. `config/accounts.json` — Thêm tài khoản, kênh farm & gán proxy

Mỗi phần tử trong mảng `"accounts"` là 1 tài khoản Discord:

```json
{
    "accounts": [
        {
            "name": "Nick_Chinh",
            "token": "DAN_DISCORD_TOKEN_CUA_BAN_VAO_DAY",
            "channels": [
                "123456789012345678"
            ],
            "proxy_id": "px_0001",
            "enabled": true
        },
        {
            "name": "Nick_Phu_1",
            "token": "DAN_TOKEN_NICK_PHU_VAO_DAY",
            "channels": [
                "987654321098765432"
            ],
            "proxy_id": null,
            "enabled": true
        }
    ]
}
```

- `name`: Tên gợi nhớ hiển thị trong log và dashboard.
- `token`: Discord User Token của tài khoản.
- `channels`: Danh sách **Channel ID** (dạng chuỗi hoặc số) nơi bot sẽ gửi lệnh farm.
- `proxy_id`: ID của proxy khai báo trong `config/proxies.json` (đặt `null` nếu chạy trực tiếp không qua proxy).
- `enabled`: `true` để bật chạy, `false` để tạm tắt nick đó.

> [!NOTE]
> Bạn cũng có thể chạy `python neura.py` -> chọn **2 (Manage Accounts)** để thêm/kiểm tra token và gán proxy qua giao diện CLI mà không cần sửa JSON tay.

---

### B. `config/proxies.json` — Cấu hình Proxy & Xoay Sticky-Session

```json
{
    "proxies": [
        {
            "id": "px_0001",
            "label": "VN-Resi-1",
            "type": "http",
            "host": "proxy.example.com",
            "port": 8080,
            "username": "user_session-abc123",
            "password": "proxy_password",
            "enabled": true
        },
        {
            "id": "px_0002",
            "label": "Socks5-Node-2",
            "type": "socks5",
            "host": "192.0.2.10",
            "port": 1080,
            "username": "myuser",
            "password": "mypassword",
            "enabled": true
        }
    ]
}
```

- **Định dạng hỗ trợ:** `http`, `https`, `socks5` (và `socks4`).
- **Cách hoạt động xoay sticky-session (AutoVote):** Nếu username proxy của bạn chứa mẫu phiên dính kiểu nhà cung cấp (ví dụ `...session-<id>...`, `...sessid-<id>...`, `...-sid-<id>...`, v.v.), khi AutoVote gặp chặn Cloudflare 403 trên Top.gg, bot sẽ tự sinh chuỗi session mới cho proxy đó để đổi IP ra ngoài mà vẫn giữ nguyên cookie phiên đăng nhập.

---

### C. `config/auth.json` — Đổi mật khẩu Web Dashboard

```json
{
    "username": "admin",
    "password": "doi_mat_khau_manh_cua_ban_o_day",
    "secret_key": "giu_nguyen_chuoi_ngau_nhien_hoac_doi_moi"
}
```

- File này bảo vệ trang đăng nhập Web Dashboard tại `http://localhost:8000`.
- **Bắt buộc hãy đổi `"password"`** khỏi giá trị mặc định (`neuraself_default_password_change_me`) trước khi sử dụng, đặc biệt nếu bạn chạy trên VPS hoặc mở cổng mạng.

---

### D. `config/settings.json` — 3 mục quan trọng cần biết

`config/settings.json` là cấu hình chung cho mọi tài khoản (khi chạy lần đầu, mỗi tài khoản sẽ được tạo thêm file riêng `config/settings_<user_id>.json` để bạn tùy chỉnh độc lập). Dưới đây là 3 mục mới quan trọng nhất:

#### 1) `multi_account` (Điều phối chạy nhiều nick)

```json
"multi_account": {
    "wave_size": 10,
    "wave_delay": [3.0, 6.0],
    "stagger_delay": [1.5, 3.5],
    "first_send_stagger_step": 4.0,
    "first_send_stagger_cap": 120.0
}
```

- `wave_size`: Số lượng tài khoản khởi động trong mỗi sóng (mặc định 10 nick/sóng).
- `wave_delay`: Thời gian nghỉ ngẫu nhiên (giây) giữa 2 sóng.
- `stagger_delay`: Thời gian giãn cách (giây) giữa các nick trong cùng 1 sóng.
- `first_send_stagger_step` & `first_send_stagger_cap`: Độ trễ tăng dần theo thứ tự nick trước khi gửi lệnh đầu tiên (tối đa 120s) để tránh cả dàn nick gửi lệnh cùng 1 giây.

#### 2) `auto_vote` + API Key giải Turnstile (`security.captcha_solver`)

```json
"security": {
    "captcha_solver": {
        "enabled": true,
        "tiered": true,
        "tier_retries": 3,
        "service": "tiered",
        "yescaptcha_api_key": "DIEN_KEY_YESCAPTCHA_NEU_CO",
        "captchaly_api_key": "DIEN_KEY_CAPTCHALY_NEU_CO",
        "anticaptcha_api_key": ""
    }
},
"auto_vote": {
    "enabled": true,
    "cooldown_hours": [12, 14],
    "jitter_seconds": [60, 600],
    "fleet_stagger_seconds": [15, 45],
    "use_account_proxy": true,
    "proxy": "",
    "webhook_notify": true,
    "turnstile_service": "",
    "yescaptcha_api_key": "",
    "captchaly_api_key": "",
    "capsolver_api_key": "",
    "turnstile_retries": 3
}
```

- Đặt `"enabled": true` trong `auto_vote` để bật tự động vote Top.gg.
- Có thể điền key giải Cloudflare Turnstile trực tiếp trong `auto_vote` (`yescaptcha_api_key`, `captchaly_api_key`, `capsolver_api_key`, chọn ưu tiên qua `turnstile_service`: `""` / `"yescaptcha"` / `"captchaly"` / `"capsolver"`, số lần thử `turnstile_retries`). Nếu để trống, hệ thống tự động dùng lại key từ `security.captcha_solver`.
- `use_account_proxy: true`: Dùng chính proxy của tài khoản (từ `accounts.json`/`proxies.json`); nếu không có thì mới dùng `auto_vote.proxy` hoặc kết nối trực tiếp.

#### 4) Hệ thống ghi Log tự động theo phiên (`Logs/DD_MM_YYYY/HHMMSS/`)

Mỗi lần khởi chạy `python neura.py`, bot tự động tạo và ghim cố định một thư mục log riêng cho phiên đó (kể cả khi chạy qua nửa đêm `00:00`, toàn bộ log vẫn nằm trong thư mục lúc khởi động):

- `Logs/<DD_MM_YYYY>/<HHMMSS>/run.log`: Log văn bản thuần (đã bỏ mã màu ANSI, xoay file ở 25 MB thành `run_001.log`).
- `Logs/<DD_MM_YYYY>/<HHMMSS>/events.jsonl`: Sự kiện dạng JSON từng dòng (`ts`, `level`, `account`, `category`, `message`, xoay ở 25 MB).
- `Logs/<DD_MM_YYYY>/<HHMMSS>/errors.jsonl`: Bản sao riêng các sự kiện `WARN`, `ERROR`, `CRITICAL`, `SECURITY`, `ALARM` để kiểm tra lỗi nhanh.
- Mọi token Discord, cookie phiên, webhook URL, mật khẩu proxy và API key đều được tự động che (`[REDACTED]`) trước khi ghi xuống ổ đĩa.

#### 3) `commands.giveaway` (Tự động tham gia Giveaway OwO Main Server)

```json
"commands": {
    "giveaway": {
        "enabled": true,
        "channels": [
            1099453684691243098,
            1168797748343099444,
            1168797827464429618
        ],
        "cooldown": 2,
        "join_delay": [40, 100],
        "backfill_limit": 6
    }
}
```

- `enabled`: Đặt `true` để bật AutoJoin Giveaway (tài khoản cần đã tham gia **OwO Bot Main Server** hoặc có quyền xem các kênh trong danh sách).
- `channels`: Danh sách Channel ID các kênh giveaway của OwO Main Server (đã điền sẵn 3 kênh phổ biến, bạn có thể thêm/bớt tùy ý).
- `join_delay`: Khoảng trễ ngẫu nhiên (40–100 giây) trước khi bấm tham gia để giống người thật.
- `backfill_limit`: Khi bot vừa online, tự quét lại tối đa 6 tin nhắn gần nhất trong mỗi kênh để không bỏ lỡ giveaway đang mở (đã tham gia rồi sẽ được bỏ qua nhờ SQLite).

---

## 5. Cách khởi chạy & Điều khiển

### Menu CLI (`python neura.py`)

Chạy lệnh sau tại thư mục gốc `neura-self_DEV`:

```bash
python neura.py
```

Menu chính gồm 3 lựa chọn:
- **`1. Start NeuraSelf`**: Khởi chạy tất cả tài khoản đang bật (`enabled: true`) và bật Web Dashboard.
- **`2. Manage Accounts`**: Mở trình quản lý tài khoản (thêm, xóa, bật/tắt, kiểm tra token, nhập hàng loạt).
- **`3. Exit`**: Thoát chương trình.

### Web Dashboard

Sau khi chọn **1. Start NeuraSelf**, mở trình duyệt và truy cập:

- **Địa chỉ:** `http://localhost:8000`
- Đăng nhập bằng tài khoản/mật khẩu trong `config/auth.json`.
- Tại đây bạn có thể theo dõi log từng nick, số cowoncy, trạng thái captcha, bật/tắt tính năng và lưu cấu hình trực tiếp (Live Sync).

### Lệnh điều khiển trực tiếp qua Chat Discord

Gõ các lệnh sau **bằng chính tài khoản đang chạy bot** trên Discord:

| Lệnh | Tác dụng |
| :--- | :--- |
| `.stop` | Tạm dừng bot thủ công (manual pause). |
| `.start` hoặc `.resume` | Tiếp tục chạy bot (sẽ chặn nếu bot đang bị khóa bởi `captcha`). |
| `.status` | In trạng thái hiện tại (`RUNNING` / `PAUSED`) và thời gian hoạt động ra console/log. |

---

## 6. Câu hỏi thường gặp / Xử lý lỗi nhanh & Lưu ý bảo mật

### Xử lý lỗi nhanh (Troubleshooting)

- **Lỗi thiếu thư viện hoặc `discord.py-self` sai phiên bản:**
  Chạy lại `python neura_setup.py --quick` hoặc `pip install -r requirements.txt --upgrade` để đồng bộ đúng commit `discord.py-self` yêu cầu.
- **Không vào được `http://localhost:8000`:**
  Kiểm tra xem bạn đã chọn `1. Start NeuraSelf` chưa (Dashboard chỉ khởi động khi bot bắt đầu chạy), hoặc kiểm tra xem cổng `8000` có bị ứng dụng khác chiếm hay bị tường lửa chặn không.
- **Báo `No active accounts` khi bấm Start:**
  Kiểm tra lại `config/accounts.json` xem đã điền token thật (không còn `YOUR_TOKEN_HERE`), `enabled` đang là `true`, và đã có ít nhất 1 channel ID hợp lệ chưa.
- **AutoVote báo lỗi Turnstile / Cloudflare:**
  Kiểm tra API key YesCaptcha hoặc Captchaly còn số dư trong `config/settings.json` (`security.captcha_solver`), và đảm bảo proxy đang hoạt động nếu chạy nhiều tài khoản cùng lúc.
- **Giveaway không tự bấm tham gia:**
  Đảm bảo nick đó đã vào **OwO Bot Main Server**, `commands.giveaway.enabled` đang là `true`, và tài khoản không đang bị tạm dừng do captcha.

### Lưu ý bảo mật

> [!WARNING]
> **TUYỆT ĐỐI KHÔNG CHIA SẺ** các file sau cho bất kỳ ai hoặc đẩy lên GitHub/mạng xã hội:
> - **Discord Token** của bạn.
> - `config/accounts.json` (chứa toàn bộ token tài khoản).
> - `config/settings_*.json` và `config/settings.json` (có thể chứa API key giải captcha, Gemini key, Discord Webhook URL).
> - `config/auth.json` (chứa mật khẩu & `secret_key` Web Dashboard).
> - `data/neura_history.db` (chứa lịch sử hoạt động, cooldown vote và giveaway theo từng tài khoản).

---

## Ảnh minh họa Dashboard

| Đăng nhập | Dashboard Desktop | Dashboard Mobile |
| :---: | :---: | :---: |
| ![Login](dashboard/static/assets/neura-auth.jpg) | ![Dashboard](dashboard/static/assets/neura-desktop-dash.jpg) | ![Mobile](dashboard/static/assets/neura-mob.jpg) |
