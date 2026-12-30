<div align="center">

**Tiếng Việt** · [English](README.en.md) · [中文](README.zh.md)

# NTA-Agent

**Trợ lý tự động chơi _Ninety Thousand Acres_: xây thành, chiếm đất, rèn đồ, gom quân, có bảng điều khiển trên trình duyệt.**

[![Tải bản mới nhất](https://img.shields.io/github/v/release/Relieq/NTA-Agent?label=T%E1%BA%A3i%20v%E1%BB%81&style=for-the-badge)](https://github.com/Relieq/NTA-Agent/releases/latest)
![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D6?style=for-the-badge&logo=windows)
![RAM](https://img.shields.io/badge/RAM-~0.5%20GB-2ea44f?style=for-the-badge)

<img src="docs/images/overview.png" alt="Trang Tổng quan" width="900">

</div>

Agent nói chuyện **thẳng với máy chủ game** chứ không bấm màn hình, nên chạy nhẹ và hằng ngày không cần mở giả lập.
Trước khi đánh một ô, nó mô phỏng trận bằng chính engine của game và chỉ đánh khi tổn thất nằm trong mức bạn cho phép
(mặc định: không mất lính nào).

> ⚠ **Rủi ro:** dùng bot có thể vi phạm điều khoản của game và dẫn tới **khóa tài khoản**. Bạn tự chịu trách nhiệm khi dùng.
>
> ⚠ **Mỗi tài khoản chỉ có một phiên:** khi agent chạy, game trong giả lập hoặc điện thoại sẽ bị đăng xuất, và ngược
> lại. Muốn tự chơi thì bấm **Dừng** trước.

_Ảnh trong trang này dùng dữ liệu mẫu: tên, UID, tọa độ và tin nhắn không phải của người chơi nào._

## Mục lục

1. [Agent tự làm gì, bạn quyết gì](#agent-tu-lam-gi)
2. [Cài đặt](#cai-dat)
3. [Thiết lập lần đầu: 7 bước](#thiet-lap)
4. [Lần chạy đầu tiên](#lan-dau)
5. [Hướng dẫn từng trang](#tung-trang)
6. [Dùng hằng ngày](#dung-hang-ngay)
7. [Nhiều tài khoản trên một máy](#nhieu-tai-khoan)
8. [Cài đặt, cập nhật, dữ liệu](#cai-dat-cap-nhat)
9. [Xử lý sự cố](#xu-ly-su-co)
10. [Dành cho người phát triển](#phat-trien)

---

<a id="agent-tu-lam-gi"></a>
## Agent tự làm gì, bạn quyết gì

| Agent tự làm | Bạn quyết |
|---|---|
| Nâng công trình theo thứ tự bạn xếp, nâng kho khi sắp lãng phí | Thứ tự xây, công trình nào bỏ qua |
| Chiếm ô quanh lãnh thổ, hội quân đánh ô khó | Đội nào đi farm, thứ tự vào trận, mức tổn thất cho phép |
| Chiêu mộ, hồi sinh, dồn lính, nâng cấp lính | Đội nào được nâng, nâng tới cấp mấy |
| Rèn lại trang bị tới khi đạt mức | Mức cần đạt và ngân sách sắt, dung luyện món nào |
| Mở rương, nhận thưởng nhiệm vụ và quà miễn phí | Chọn tướng, chính sách và các lựa chọn mở khóa |
| Báo địch áp sát, kho sắp đầy, trận mất lính | Đường dig, chỗ xây Cứ Điểm và công trình tài nguyên |
| | Tin nhắn, thư, mọi giao dịch ở chợ |

Agent không tiêu ingot, không xem quảng cáo, không tự mua bán và không tự nhắn tin.

---

<a id="cai-dat"></a>
## Cài đặt

**Cần có:**

- Windows 10 hoặc 11.
- **LDPlayer 14** hoặc **LDPlayer 9**, tải ở ldplayer.net. Muốn chạy nhiều tài khoản thì dùng LDPlayer 14.
- Game **Ninety Thousand Acres** đã cài trong LDPlayer.
- (Tùy chọn) khóa OpenAI API, chỉ cần nếu muốn ra lệnh bằng lời ở trang [Ra lệnh](#ra-lenh).

**Các bước:**

1. Tải **`NTA-Agent-<phiên bản>-full.zip`** từ [trang Releases](https://github.com/Relieq/NTA-Agent/releases/latest).
2. Giải nén vào thư mục **bạn có quyền ghi**, ví dụ `D:\NTA-Agent\`. Đừng để trong `C:\Program Files`.
3. Chạy **`NTA-Agent.exe`**. Trình duyệt mở bảng điều khiển tại `http://127.0.0.1:8787`.
   - Windows SmartScreen chặn: bấm **More info → Run anyway** (app chưa được ký số).
   - Phần mềm diệt virus chặn: dùng **`NTA-Agent.bat`**, hai file làm y hệt nhau.
4. Lần đầu, bảng điều khiển mở sẵn trang **Cài đặt**. Làm tiếp 7 bước bên dưới.

Không cần cài Python hay Node, app đã kèm sẵn.

---

<a id="thiet-lap"></a>
## Thiết lập lần đầu: 7 bước

<img src="docs/images/setup.png" alt="Khung Thiết lập lần đầu, cả 7 bước đã đạt" width="560">

Mở LDPlayer, đăng nhập game một lần, rồi vào **Cài đặt → Thiết lập lần đầu** và bấm **Chạy tất cả các bước**. Bước nào
lỗi sẽ hiện cách sửa; sửa xong bấm **Chạy lại**. Nút **Bật** chỉ bấm được khi đủ 7 bước.

<a id="buoc-1-adb"></a>
### Bước 1: Tìm ADB

App tự tìm `adb.exe` của LDPlayer. Nếu không thấy, nhập đường dẫn vào ô **Đường dẫn adb.exe** trong trang Cài đặt, ví dụ
`C:\LDPlayer\LDPlayer14\adb.exe`, lưu rồi chạy lại.

<a id="buoc-2-gia-lap"></a>
### Bước 2: Kết nối giả lập

- **LDPlayer 14:** **tắt** giả lập, mở `LDPlayer14\vms\config\leidian0.config`, sửa `"basicSettings.adbDebug": 0` thành
  `1`, lưu rồi bật lại giả lập.
- **LDPlayer 9:** vào **Cài đặt LDPlayer → Khác → Gỡ lỗi ADB**, chọn **Mở kết nối cục bộ**.
- Nếu mở nhiều máy ảo, nhập đúng thiết bị (ví dụ `emulator-5554`) vào ô **Thiết bị ADB**.

<a id="buoc-3-root"></a>
### Bước 3: Quyền root

Vào **Cài đặt LDPlayer → Khác → Quyền ROOT = Bật**, lưu lại rồi **khởi động lại LDPlayer**. App cần root để đọc mã thiết bị
và token đăng nhập của game; chỉ đọc, không sửa gì.

<a id="buoc-4-game"></a>
### Bước 4: Phiên bản game

App kiểm tra game đang cài có đúng phiên bản nó hỗ trợ không. Lệch phiên bản có thể khiến agent gửi lệnh sai. Nếu game vừa
cập nhật mà app chưa có bản mới, bạn có thể bấm **Bỏ qua** (tự chịu rủi ro) hoặc chờ bản mới của app.

<a id="buoc-5-du-lieu-game"></a>
### Bước 5: Dữ liệu game

App **không** kèm dữ liệu của game. Bước này lấy file cài đặt game (APK) **từ chính giả lập của bạn** rồi trích giao thức, các
bảng số liệu và engine trận đánh vào thư mục dữ liệu riêng của bạn. Khóa giải mã được tự tìm trong bản game đó.

Mất khoảng 10–30 giây. Phải **dừng agent** trước khi chạy lại bước này.

<a id="buoc-6-distinct-id"></a>
### Bước 6: Mã thiết bị

Đọc mã thiết bị mà game dùng khi đăng nhập. Nếu lỗi, mở game một lần cho tới màn hình chính rồi chạy lại.

<a id="buoc-7-token"></a>
### Bước 7: Token đăng nhập

1. Trong LDPlayer, mở game và **đăng nhập** (Google, Facebook…).
2. **Thoát hẳn game** (vuốt tắt).
3. Chạy lại bước này. Phải dừng agent trước.

---

<a id="lan-dau"></a>
## Lần chạy đầu tiên

Nên làm bốn việc này trước khi để agent chạy một mình:

1. **Trang Quân đội:** đánh dấu cột **Nhóm farm** cho các đội muốn agent dùng (tối đa 5), dùng mũi tên xếp đội khiên hoặc đội
   muốn vào trận trước lên đầu, rồi bấm **Lưu thay đổi**.
2. **Trang Xây dựng:** đánh dấu và xếp các công trình muốn nâng.
3. Bấm **Bật** ở góc trên. Dòng trạng thái chuyển sang **Đang chạy**. Game trong giả lập bị đăng xuất là bình thường; có thể
   tắt LDPlayer.
4. **Trang Tổng quan:** xem các đội đang làm gì và khung **Chờ bạn quyết định**. Chính sách và các lựa chọn mở khóa luôn chờ bạn.

Các nút ở góc trên: **Tạm dừng** thì agent vẫn đăng nhập và theo dõi nhưng không gửi lệnh nào; **Dừng** thì đăng xuất để bạn tự
chơi. Nút **Nền tối** đổi màu giao diện.

---

<a id="tung-trang"></a>
## Hướng dẫn từng trang

### Tổng quan

Dòng chữ lớn cho biết việc quan trọng nhất đang diễn ra. Bên dưới là tài nguyên (thêm bao nhiêu mỗi giờ, bao lâu thì đầy), từng
đội đang làm gì, hàng đợi xây, việc chờ bạn quyết, cảnh báo và các việc vừa xảy ra.

Trang này cũng cho biết agent đang **để dành** bao nhiêu ô giàu tài nguyên, theo từng loại đất và cấp. Xem
[Thể lực và ô để dành](#the-luc).

### Quân đội

<img src="docs/images/armies.png" alt="Trang Quân đội: nhóm farm, thứ tự vào trận, nâng cấp lính" width="900">

- **Nhóm farm:** các đội agent dùng để chiếm đất. Đội nào một mình đủ thắng thì đi riêng; không đủ thì cả nhóm **hội quân** ở ô kề
  có hướng vào thuận lợi nhất rồi cùng đánh.
- **Thứ tự vào trận:** kéo thả hoặc bấm mũi tên. Đội đứng đầu vào trận trước.
- **Tên đội:** bấm để xem từng người lính.
- **Nâng cấp lính:** tốn sách kinh nghiệm và lương. Có hai cách:
  - _Nâng trực tiếp:_ đội về thành và ở Thao Trường tới khi xong.
  - _Nâng bằng đội dư:_ agent đề xuất một đội dư, bạn xác nhận. Đội dư nâng ở thành rồi ra ô kề đội chính để **tráo lính cùng
    loại**, nên đội chính vẫn đi farm. Agent chỉ nâng đúng số lính mà nhóm farm đang thiếu.
- **Giữ biên:** bật thì agent chiếm trước các ô trống sát quân hoặc đất địch.

Agent cũng tự chiêu mộ, hồi sinh và dồn lính cho đủ đội. Đổi tên đội, tạo nhóm quân hay tráo lính thì làm ở trang
[Ra lệnh](#ra-lenh).

<a id="the-luc"></a>
#### Thể lực và ô để dành

Thể lực chỉ trả cho **rương** của ô đất. Hết thể lực agent vẫn mở rộng được, chỉ là không có rương. Vì vậy:

- Hết thể lực thì các ô giàu (cấp 3 trở lên) đánh được sẽ **để dành** cho 50 thể lực hồi lại lúc 5 giờ sáng (giờ Việt Nam). Thấy ô
  giàu hơn thì nó thay ô nghèo nhất trong danh sách.
- Thể lực chỉ còn vừa đủ cho các ô giàu thì ô cấp 1–2 tạm chờ, nhiều nhất 6 giờ mỗi ngày.
- Đấu tự do không giới hạn thể lực nên không để dành ô nào.

Đất trong vòng 6 ô quanh thành người chơi còn **được bảo hộ** thì agent bỏ qua tới khi hết bảo hộ.

### Lãnh thổ

<img src="docs/images/territory.png" alt="Bản đồ lãnh thổ, đang chọn một ô lương cấp 3" width="900">

Xanh lá là đất của bạn, xanh dương là thành chính, đỏ là đất người khác. Ô viền vàng là ô giàu tài nguyên chưa chiếm. Chữ trong ô là loại đất và cấp:
**L** lương, **G** gỗ, **Đ** đá (L3 là lương cấp 3). Số trong vòng tròn cam là chỗ gợi ý xây Cứ Điểm.

Lăn chuột hoặc bấm **Phóng to** để phóng, kéo để di chuyển, bấm một ô để xem việc làm được ở đó:

- **Xây Cứ Điểm ở đây:** trên bất kỳ ô trống nào của bạn, kể cả ở biên giới.
- **Xây Nông Trại, Xưởng Cưa hoặc Mỏ Đá:** trên đất lương, gỗ, đá **từ cấp 2**. Thiếu tài nguyên thì agent để dành rồi xây; thiếu cấp
  Kho hay Kho Lương thì nâng trước.
- **Hủy xây:** bấm ô đang xây.

Agent mở rộng kiểu bạch tuộc: vươn tới ô giàu trước. Bị đồng minh bao quanh cũng không kẹt, vì ô kề đất đồng minh cũng đánh được.

#### Dig theo đường bạn vẽ

<img src="docs/images/dig.png" alt="Đường dig 14 ô với hai Cứ Điểm được đề xuất" width="900">

1. Bấm **Vẽ đường dig**, giữ chuột trái và **kéo qua từng ô**, bắt đầu từ đất của bạn hoặc ô kề đất đồng minh. Kéo ngược để xóa; giữ
   Shift hoặc dùng chuột phải để di chuyển bản đồ.
2. Bấm **Đánh giá đường**. Agent chấm từng ô: địa hình, đất người khác, khoảng cách tới địch, ô chưa đánh nổi kèm tổn thất, thời gian,
   thể lực. Bước này **chưa gửi lệnh nào vào game**, nên cứ sửa và đánh giá lại tùy ý.
3. Bấm **Xác nhận đường**. Agent đề xuất chỗ đặt Cứ Điểm, khoảng 7 ô một cái; bấm ô trên đường để thêm hoặc bỏ.
4. Bấm **Xác nhận kế hoạch dig**. Nhóm farm đi **đúng đường, đúng thứ tự đã vẽ**. Gặp ô chưa đánh nổi hoặc bị người khác chiếm thì
   chờ và báo, không tự đi vòng.

Không muốn tự vẽ thì bấm một ô xa rồi chọn **Gợi ý đường tới đây**, sau đó sửa lại nếu cần.

### Xây dựng

<img src="docs/images/build.png" alt="Trang Xây dựng: thứ tự xây và hàng đợi" width="900">

- **Thứ tự xây:** agent chỉ nâng công trình được đánh dấu, từ trên xuống. Kéo thả hoặc bấm mũi tên để đổi.
- **Kho và Kho Lương** đứng ngoài thứ tự này. Agent chỉ nâng khi tài nguyên và rương thật sự sắp lãng phí, hoặc khi có việc tốn nhiều
  hơn sức chứa. Khung **Tự nâng kho khi sắp lãng phí** cho biết từng điều kiện đã đạt chưa.
- **Hủy:** công trình bạn đã hủy thì agent để yên cho tới khi bạn bấm **Cho nâng lại**.

### Trang bị

<img src="docs/images/forge.png" alt="Trang Trang bị: đặt mục tiêu rèn lại" width="900">

1. Bấm **Đặt mục tiêu** ở món muốn rèn, chọn hiệu ứng mong muốn.
2. Nhập mức tối thiểu. Khoảng rèn ra được hiện ngay bên dưới, ví dụ 150 đến 180%.
3. Đặt **ngân sách sắt** rồi bấm **Rèn lại món này**. Agent rèn tới khi đạt hoặc hết ngân sách.

Vài trường hợp riêng:

- **Giáp Minh Quang, Đao Bách Tích:** mỗi lần rèn chỉ cộng 1%, tối đa 50 lần, nên bạn đặt **số lần rèn** thay cho mức chỉ số.
- **Trang bị chuyên dụng:** dòng nào đạt mức thì agent **khóa** lại, rồi dùng máy cố định (ngân sách riêng) để rèn dòng còn lại.
- **Dung luyện:** bạn chọn món phụ, xem trước rồi xác nhận. Agent không tự dung luyện.
- **Món vừa mở khóa** được chế tạo trước; trong lúc chờ đủ tài nguyên, việc rèn lại tạm dừng.

### Tướng

<img src="docs/images/heroes.png" alt="Trang Tướng: các vị trí ở Tướng Điện" width="900">

Xem từng vị trí ở Tướng Điện và thẻ của mỗi tướng: hóa thân từ lính nào, cộng bao nhiêu máu và công, kỹ năng, thao lược. Bạn có thể:

- **Chọn tướng** cho vị trí trống. Game không cho đổi lại, nên trang hỏi xác nhận trước.
- **Cho một người lính hóa thân** thành tướng: chọn đội đang rảnh và chưa có tướng, rồi chọn người lính.

Tướng tử trận thì trang hiện giờ hồi.

<a id="ra-lenh"></a>
### Ra lệnh (cần khóa OpenAI)

<img src="docs/images/chat.png" alt="Trang Ra lệnh: đề xuất tạo nhóm quân chờ xác nhận" width="900">

Viết lệnh bằng tiếng Việt. Lệnh đụng tới quân (tạo nhóm, tráo, giải tán, đổi tên) hiện thẻ đề xuất và chỉ
chạy khi **bạn bấm Xác nhận**. Lệnh đổi chiến thuật, như mức tổn thất cho phép, có hiệu lực **ngay**. Ví dụ:

| Bạn nhắn | Agent làm |
|---|---|
| _Tạo nhóm 5 đội gồm 1 đội khiên lớn và 4 đội cường nỏ, đặt tên Đội 1 đến Đội 5_ | Dồn lính từ các đội hỗn hợp, chiêu mộ phần thiếu, đặt tên |
| _Tráo 1 lính thợ săn của Đội 3 với lính cung độc nằm cuối Đội 5_ | Gọi hai đội tới cùng một ô rồi tráo |
| _Giải tán 2 lính thấp cấp của Đội 1_ | Hiện thẻ ghi rõ lính nào sẽ mất, chờ xác nhận |
| _Đổi tên D1 thành Dự bị_ | Đổi tên khi đội rảnh |
| _Cho phép tổn thất tối đa 3% khi chiếm ô_ | Đổi mức tổn thất cho phép, có hiệu lực ngay |

Tên đội phải khớp đội có thật, nếu không agent hỏi lại thay vì đoán.

### Trò chuyện

<img src="docs/images/talk.png" alt="Trang Trò chuyện với kênh liên minh" width="900">

Chat liên minh (cả kênh con), bạn bè và PM, kèm số tin chưa đọc. Mở PM mới bằng tên hoặc UID. Chỉ gửi đúng tin bạn gõ: agent và bộ não
không đọc hay gửi thay. Nút **Tắt** cạnh Liên minh làm agent bỏ qua tin liên minh.

Giới hạn của game vẫn giữ: 120 ký tự (chữ có dấu tính 2), gửi dồn dập thì phải nghỉ 30 giây. Không có chat thế giới.

### Hộp thư và Chợ

- **Hộp thư:** đọc thư, nhận quà, xóa thư. Kho không đủ chỗ thì báo trước sẽ mất bao nhiêu. Quà chọn tướng phải nhận trong game.
- **Chợ:** mua, đăng bán, gỡ hàng, đổi với hệ thống, tặng tài nguyên. Việc nào cũng do bạn bấm và xác nhận; khi tặng, trang hiện tên và
  UID người nhận trước. Cần có Chợ Tự Do hoặc Chợ Liên Minh; khu xếp hạng không có chợ.

### Cố vấn và Nhật ký

<img src="docs/images/advisor.png" alt="Trang Cố vấn: khuyến nghị và cảnh báo" width="900">

**Cố vấn** cảnh báo địch áp sát, dự báo kho đầy và gợi ý chỗ đặt Cứ Điểm. Trận nào mất lính agent đều ghi lại và mô phỏng lại để biết nên
cho đội nào vào trước. **Nhật ký** liệt kê mọi việc agent đã làm.

### Phần thưởng agent tự nhận

- **Nhiệm vụ hướng dẫn:** nhận ngay khi đạt. Phần thưởng chỉ có lương, gỗ, đá mà kho không đủ chỗ thì đợi, muộn nhất 1 giờ.
- **Vòng quay may mắn:** 10 lượt miễn phí mỗi ngày.
- **Vàng và token chiến miễn phí** ở cửa hàng, khi hết thời gian chờ.
- **Gói tân thủ:** từng ngày đến hạn, nếu bạn có gói.

Lịch nhận hiện ở trang Tổng quan, khung **Phần thưởng và nhiệm vụ**.

---

<a id="dung-hang-ngay"></a>
## Dùng hằng ngày

### Có cần bật LDPlayer không?

**Không.** Mỗi lần đăng nhập, máy chủ trả một token mới và agent lưu lại cho lần sau, nên khởi động lại agent hay cả máy đều không
cần LDPlayer. Chỉ cần nó trong các trường hợp sau:

| Trường hợp | Làm gì |
|---|---|
| Thiết lập lần đầu | Làm [7 bước](#thiet-lap). |
| **Token hỏng**, thường là sau khi bạn tự vào game | Agent **tự mở LDPlayer**, lấy token mới rồi tắt lại. Giả lập bạn đang dùng thì không bị đụng tới. Nếu vẫn thất bại, agent báo **Dừng vì lỗi**: mở LDPlayer, đăng nhập game, thoát hẳn game, chạy lại bước 7 rồi bấm **Bật**. Không muốn agent tự mở thì bỏ dấu **Tự bật giả lập khi cần token** ở Cài đặt. |

### Khi game cập nhật

Không cần giả lập. Dừng agent, vào **Cài đặt → Dữ liệu game → Cập nhật dữ liệu game**: app tải APK từ trang tải chính thức, kiểm tra file, trích
lại dữ liệu và sao lưu bản cũ. Bảng điều khiển tự kiểm tra mỗi 6 giờ và báo khi có bản mới.

### Khởi động lại

- **Cả ứng dụng:** góc trên, **Ứng dụng → Khởi động lại ứng dụng**, rồi bấm **Bật** lại từng agent.
- **Máy tính:** không có gì tự bật lại. Chạy `NTA-Agent.exe` rồi bấm **Bật**.
- **Chỉ đóng trình duyệt:** agent vẫn chạy tiếp.

### Tốn bao nhiêu RAM?

Đo trên máy Windows 11, một tài khoản:

| Thành phần | RAM |
|---|---|
| Mô phỏng trận (Node, chạy engine trận của game) | ~380 MB |
| Agent (Python) | ~45 MB |
| Bảng điều khiển (Python) | ~40 MB |
| **Tổng** | **~0,5 GB** |
| _LDPlayer, khi mở_ | _~1,7 GB, không cần khi chạy hằng ngày_ |

---

<a id="nhieu-tai-khoan"></a>
## Nhiều tài khoản trên một máy

<img src="docs/images/accounts.png" alt="Khung Tài khoản trong trang Cài đặt" width="560">

Một bảng điều khiển chạy được nhiều tài khoản, dùng chung một máy ảo LDPlayer 14. Mỗi tài khoản nằm trong một **hồ sơ Android** riêng (tối đa 4),
có agent, cài đặt và nhật ký riêng.

1. Trong LDPlayer: Cài đặt Android → Hệ thống → Nhiều người dùng, thêm một hồ sơ. Cài game trong hồ sơ đó từ Play Store rồi đăng nhập tài
   khoản thứ hai.
2. Trên bảng điều khiển: **Cài đặt → Tài khoản → Tìm tài khoản → Thêm**. Các lựa chọn được chép từ tài khoản 1, trừ phần chọn đội.
3. Chọn tài khoản ở góc trên bên trái (hiện tên trong game và UID) rồi bấm **Bật**.

Cần biết:

- **Mở game** mở đúng game của tài khoản đang xem, khỏi phải tự đổi hồ sơ.
- **Chuyển từ máy khác sang:** máy cũ bấm **Xuất dữ liệu**, máy này bấm **Nhập dữ liệu**. File không có mã đăng nhập hay tin nhắn. Mỗi tài
  khoản chỉ nên chạy agent trên một máy.
- **Đăng nhập ở nơi khác:** agent của tài khoản đó dừng và chờ bạn bấm Bật, tài khoản kia vẫn chạy.
- **Một tài khoản bị game khóa:** mọi agent dừng, bạn tự quyết có bật lại tài khoản kia không.
- Agent cần LDPlayer mà bạn đang mở game của tài khoản kia thì nó chờ bạn đóng game.

---

<a id="cai-dat-cap-nhat"></a>
## Cài đặt, cập nhật, dữ liệu

### Các mục trong trang Cài đặt

| Mục | Ý nghĩa |
|---|---|
| Khóa OpenAI | Tùy chọn, dùng cho trang Ra lệnh. Tính phí vào tài khoản OpenAI của bạn. Nút **Kiểm tra khóa OpenAI** thử miễn phí. |
| Bộ não tự chạy | Mặc định tắt: chỉ tốn phí khi bạn nhắn ở trang Ra lệnh. Bật thì agent gọi OpenAI vài phút một lần để viết khuyến nghị và rút bài học. |
| Mô hình, giới hạn lượt gọi | Chọn từ danh sách của tài khoản OpenAI của bạn (mặc định `gpt-4o-mini`), và số lần gọi tối đa mỗi phiên. |
| Giữ máy không ngủ | Màn hình vẫn tắt được. Không chặn được việc gập nắp hay bấm nút nguồn. |
| Đường dẫn adb.exe, Thiết bị ADB | Chỉ nhập khi app không tự dò được. |
| Khóa XXTEA | Để trống: app tự tìm trong bản game của bạn. |

Khóa được **mã hóa bằng tài khoản Windows của bạn**: chép file sang máy khác sẽ không đọc được, và trang không bao giờ hiện lại đầy đủ.

### Cập nhật ứng dụng

- Có bản mới thì thanh thông báo hiện trên cùng. Bấm **Cập nhật**: agent dừng, app tải bản mới, kiểm tra file rồi tự khởi động lại sau khoảng
  1 phút. Dữ liệu và cài đặt của bạn được giữ nguyên.
- Bản mới không khởi động được thì app **tự quay về** bản cũ. Muốn tự quay về: **Cài đặt → Quay về bản trước** (giữ 2 bản gần nhất).

### Dữ liệu nằm ở đâu

Mọi thứ của riêng bạn ở `%LOCALAPPDATA%\NTA-Agent\`:

| Tên | Nội dung |
|---|---|
| `settings.json` | Cài đặt, khóa đã mã hóa |
| `token.txt` | Token đăng nhập game. **Đừng gửi cho ai.** |
| `gamedata\` | Dữ liệu trích từ APK của bạn |
| `run\` | Trạng thái agent và nhật ký (`agent.log`, `errors.jsonl`) |
| `accounts\` | Token, trạng thái và nhật ký của các tài khoản thêm vào |
| `backups\` | Các bản app cũ |

**Gỡ cài đặt:** xóa thư mục app và thư mục trên.

---

<a id="xu-ly-su-co"></a>
## Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Trình duyệt không mở | Tự mở `http://127.0.0.1:8787`. Cổng bận thì app chuyển sang 8788, 8789… |
| Nút **Bật** không bấm được | Vào Cài đặt, chạy các bước chưa đạt. |
| Agent báo **Dừng vì lỗi** | Bấm **Xem lỗi** trong khung đỏ. Lỗi token: xem [Dùng hằng ngày](#dung-hang-ngay). |
| Game trong giả lập bị đăng xuất | Bình thường: agent và game dùng chung một phiên. |
| Lãnh thổ không mở rộng thêm | Hết thể lực **không** chặn mở rộng. Thường là mọi ô kề đều vượt mức tổn thất cho phép, hoặc các đội đang bận. Xem trang Cố vấn và Nhật ký. |
| Hết thể lực, agent không đánh ô giàu | Bình thường: các ô đó đang [để dành](#the-luc). |
| Agent thôi hội quân giữa chừng | Tình hình đã đổi, ví dụ một đội mất lính hay ô bị người khác chiếm. Trang Tổng quan ghi lý do. |
| Không thấy nút xây Nông Trại, Xưởng Cưa, Mỏ Đá | Đất cấp 1 không xây được, cần từ cấp 2. |
| Đổi tên đội chưa thấy tác dụng | Game chỉ cho đổi khi đội rảnh; agent tự thử lại khi đội về. |
| Tráo lính báo không có đội tên đó | Gõ đúng tên đội như ở trang Quân đội. |
| Cập nhật báo `being used by another process` | Đóng cửa sổ Explorer, terminal hay trình soạn thảo đang mở trong thư mục NTA-Agent, **Dừng** agent rồi thử lại. File nào bị giữ được ghi ở `run\updater.log`. |
| Bước 5 báo không tìm được khóa | Game có thể đã đổi cách lưu khóa: báo người chia sẻ app, hoặc nhập **Khóa XXTEA** ở Cài đặt. |

---

<a id="phat-trien"></a>
## Dành cho người phát triển

Mã nguồn Python 3.12 (venv `.venv`), phần mô phỏng trận chạy Node ≥ 18. Kiến trúc và lộ trình ở `docs/ROADMAP.md`, ghi chú vận hành ở
`CLAUDE.md`.

```bash
.venv/Scripts/python.exe -m pytest -q                         # test
.venv/Scripts/python.exe -m ruff check nta_agent tests        # lint
.venv/Scripts/python.exe tools/launch_detached.py dashboard   # chạy bảng điều khiển từ mã nguồn
```

Đóng gói bản phát hành (commit trước, vì chỉ file git đang theo dõi mới được đóng gói):

```bash
.venv/Scripts/python.exe tools/package.py --version 0.1.0 --notes "..."
# -> dist/NTA-Agent-<v>-full.zip, dist/NTA-Agent-<v>-app.zip, dist/manifest.json
gh release create v0.1.0 dist/NTA-Agent-0.1.0-full.zip dist/NTA-Agent-0.1.0-app.zip dist/manifest.json
```

`dist/` chỉ giữ bản mới nhất. App tự cập nhật từ `releases/latest` của repo này: dùng gói `app` (nhỏ) khi Python và Node kèm theo không đổi, ngược lại
dùng gói `full`.
