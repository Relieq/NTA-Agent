# Điều khiển nhiều tài khoản trên một máy

Mục tiêu: một dashboard, nhiều tài khoản game, mỗi tài khoản một agent chạy độc lập, chung một
máy ảo LDPlayer. Dùng cho 2 tài khoản; số lượng không viết cứng trong code.

Đã duyệt 2026-12-29: hồ sơ Android thứ 2 trong máy ảo hiện tại (không tạo máy ảo thứ 2); ô chọn tài khoản
trên một dashboard; agent của tài khoản mới mặc định tắt; tài khoản chưa có dữ liệu thì chép lựa chọn từ tài
khoản 1 trừ phần chọn đội; bị đăng nhập ở máy khác thì agent đó dừng hẳn; có nút Xuất và Nhập dữ liệu.

Không làm: che giấu việc các tài khoản chung máy, tạo hồ sơ Android từ dashboard, phối hợp hai tài khoản
với nhau (chuyển tài nguyên, đánh chung), chạy một tài khoản trên hai máy.

## 1. Đã kiểm chứng
- Android 14 của LDPlayer cho tối đa 4 người dùng, 3 người dùng chạy cùng lúc. Hồ sơ TK2 (user 10) đã đăng nhập game.
- Dữ liệu game của hồ sơ N ở `/data/user/N/twgame.global.acers`; token của hai hồ sơ đọc được riêng và khác nhau.
- Hồ sơ phụ tắt sau mỗi lần khởi động máy ảo: cần `am start-user -w N` trước khi mở game của nó.
- Một agent cùng dashboard và máy mô phỏng tốn khoảng 100 MB RAM.
- `game/OnKick` loại 0 = tài khoản đăng nhập từ thiết bị khác (`ui.kick_msg`). Hiện agent bỏ qua loại này nên coi là rớt mạng.

Chưa kiểm chứng: bấm Google Login trong TK2 có hiện bảng chọn tài khoản không (bước 4 của mục 9).

## 2. Lưu trữ
`<data>` là `build/` khi chạy từ repo, `%LOCALAPPDATA%\NTA-Agent\` ở bản cài.

    <data>/accounts.json              danh sách tài khoản
    <data>/run, <data>/token.txt      tài khoản 1 ("main"), giữ nguyên chỗ cũ, không di chuyển gì
    <data>/accounts/<id>/run          tài khoản khác
    <data>/accounts/<id>/token.txt
    dùng chung: settings.json, gamedata, backups, dashboard.pid, nhật ký cập nhật

Mỗi mục trong `accounts.json`: `id` (`main`, `u10`), `android_user`, `name`, `distinct_id`. Không có file thì coi như
chỉ có `main`, nên người dùng một tài khoản không thấy khác gì. `distinct_id` đọc từ chính bản game của hồ sơ đó.

Tiến trình agent nhận `NTA_ACCOUNT=<id>`; `paths.run_dir()` và `paths.token_path()` trả về chỗ của tài khoản đó.
Dashboard không đặt biến này nên các file dùng chung vẫn ở chỗ cũ. `NTA_DISTINCT_ID`, `NTA_TOKEN_PATH`, `NTA_LOG_DIR`
trong `.env` chỉ áp dụng cho `main`. `NTA_ACCOUNT` lạ thì báo lỗi và thoát, không bao giờ lùi về `main`.

## 3. Dashboard
- Server giữ cho mỗi tài khoản một bộ `cfg`, `supervisor`, lịch sử chat. Trang gửi `?account=<id>` ở mọi yêu cầu;
  thiếu thì là `main`, lạ thì trả lỗi 400.
- `api.js` là chỗ duy nhất thêm tham số này. Tài khoản đang xem lưu trong trình duyệt; đổi tài khoản thì tải lại
  trang, để không lẫn dữ liệu của hai bên. Các mục "đã ẩn" và vị trí bản đồ lưu riêng theo tài khoản.
- Ô chọn ở góc trên, chỉ hiện khi có từ 2 tài khoản: tên, trạng thái agent, và dấu cảnh báo nếu tài khoản kia có quân địch
  đang tới, bị chiếm thành, dừng vì lỗi hoặc bị khóa. Bật, Tạm dừng, Dừng chỉ tác động tài khoản đang xem.
- Khởi động lại ứng dụng, Thoát hẳn và cập nhật ứng dụng dừng mọi agent. Cập nhật dữ liệu game đòi mọi agent đã dừng.
- Cài đặt có mục **Tài khoản**: Tìm tài khoản, đổi tên, Mở game, Xuất dữ liệu, Nhập dữ liệu, Gỡ khỏi danh sách
  (chỉ khi agent đã dừng; không xóa dữ liệu).

**Tìm tài khoản:** bật LDPlayer nếu đang tắt, liệt kê hồ sơ Android có cài game, đọc mã thiết bị và token của
từng hồ sơ (không hiện, không ghi log giá trị). Hồ sơ chưa đăng nhập game thì hiện "chưa đăng nhập", không thêm được.
Người chơi bấm Thêm cho từng cái. Tên mặc định là tên hồ sơ Android, đổi được.

**Mở game:** thay cho shortcut "Game TK2". Agent của tài khoản đó đang chạy thì hỏi lại trước, vì mở game sẽ làm agent dừng.

## 4. LDPlayer dùng chung
Agent chỉ cần LDPlayer khi mã đăng nhập hết hiệu lực. Mọi việc đụng tới LDPlayer (lấy mã, Tìm tài khoản, Mở game,
Thiết lập) phải giữ khóa file `<data>/emulator.lock`, từ trước lúc bật máy ảo tới khi đã tắt xong. Hệ điều hành tự nhả
khóa khi tiến trình chết. Bên đến sau chờ tối đa 10 phút rồi báo lỗi rõ ràng.

Trước khi mở lại game để đăng nhập, agent xem app đang hiện trên màn hình. Nếu là game của **hồ sơ khác** thì người
chơi đang dùng: agent chờ, dashboard báo "Cần LDPlayer để đăng nhập lại, đang chờ bạn đóng game của tài khoản kia", mỗi phút
xem lại một lần. Khóa không bị giữ trong lúc chờ này.

Mọi lệnh đọc token, dừng, mở game đều kèm số hồ sơ. Cập nhật app game trong máy ảo ảnh hưởng mọi hồ sơ, nên
cũng tuân theo luật chờ trên.

## 5. Bị đăng nhập ở máy khác
`OnKick` loại 0 dừng agent như loại 2 và 3 (thoát sạch, không phải lỗi), ghi sự kiện `login_elsewhere`. Không đăng nhập
lại, không bật LDPlayer. Banner: "Tài khoản đang đăng nhập ở máy khác. Agent đã dừng, bấm Bật khi muốn agent chơi tiếp."
Bấm Bật sẽ đẩy máy kia ra, và banner nói rõ điều đó. Agent của tài khoản khác không bị ảnh hưởng.

Nếu tín hiệu bị mất vì rớt mạng đúng lúc đó, agent vẫn đăng nhập lại như hiện nay; không có cách phân biệt.

## 6. Một tài khoản bị khóa
Dừng agent của **mọi** tài khoản và báo rõ tài khoản nào bị khóa. Tài khoản còn lại chạy tiếp hay không là do người
chơi tự bấm Bật; ứng dụng không tự bật lại. Dashboard là bên theo dõi và dừng các agent khác. Dashboard đang tắt thì
agent kiểm tra file khóa của các tài khoản khác mỗi vòng.

## 7. Dữ liệu ban đầu, Xuất và Nhập
- **Xuất:** tải về file zip gồm `profile`, `forge_targets`, `held_builds`, `talk_settings`, `lessons`, `injury_origins` (.json).
  Không bao giờ có token, `settings.json` hay tin nhắn.
- **Nhập:** agent phải đang dừng. Chỉ nhận đúng 6 tên file trên, tối đa 2 MB sau khi giải nén, đúng kiểu dữ liệu;
  sai một file thì không ghi file nào. Bản cũ được sao lưu trước khi ghi đè. Nếu thành chính trong file khác thành
  chính hiện tại thì báo "có vẻ là dữ liệu của tài khoản khác" và hỏi lại.
- **Tài khoản mới chưa có dữ liệu:** chép từ `main` thứ tự xây, công trình bỏ qua, cách đánh, né quái, giữ biên, mức nâng
  lính, bật/tắt rèn và chat. Để trống: nhóm đội, đội hình, vai trò, đội luyện cấp, mục tiêu rèn, điểm điều quân.
- File TK2.zip của người chơi (đã kiểm tra: 5 file hợp lệ, thành chính khác tài khoản 1) sẽ được nhập bằng chính nút này.

## 8. Cập nhật dữ liệu game và chi phí
Hai agent có thể cùng thấy game ra bản mới: việc tải và giải nén giữ khóa `<data>/gamedata.lock`; bên đến sau thấy dữ
liệu đã mới thì dùng luôn. Bộ não gọi OpenAI theo từng tài khoản, giới hạn số lần gọi tính riêng, nên chi phí khoảng gấp đôi.

## 9. Thứ tự làm
1. Lưu trữ và `NTA_ACCOUNT`.
2. Dừng khi bị đăng nhập ở máy khác, và khi một tài khoản bị khóa.
3. Dashboard nhiều tài khoản, ô chọn.
4. LDPlayer theo hồ sơ, khóa, luật chờ; Tìm tài khoản, Mở game.
5. Xuất, Nhập, chép lựa chọn ban đầu.
6. README, rồi một bản phát hành chung.

## 10. Kiểm thử
Chỉ dùng server và máy ảo giả; không đăng nhập game thật. Phải có ca: tài khoản lạ không lùi về `main`; hai tài khoản
không ghi lẫn file; `.env` không áp cho tài khoản 2; dừng một agent không đụng agent kia; loại 0 không gọi lấy mã mới;
hai tiến trình tranh khóa; tiến trình chết thì khóa nhả; zip có tên lạ, đường dẫn `../`, quá cỡ đều bị từ chối;
bản xuất không chứa token; người chỉ có một tài khoản nâng cấp lên không mất gì.

Người chơi thử thật lần cuối: bấm Bật cho tài khoản 2, xem cả hai agent cùng chạy.
