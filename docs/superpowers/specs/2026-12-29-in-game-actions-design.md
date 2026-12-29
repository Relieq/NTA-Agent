# Làm việc trong game ngay trên dashboard

Mục tiêu: người chơi không phải dừng agent để mở game (mỗi lần đăng nhập đá phiên kia ra).
Duyệt 2026-12-29. Mỗi phần xong là dùng được, làm theo thứ tự:

1. **Công trình tài nguyên + hủy xây** (xong). Người chơi tự chọn ô, agent không gợi ý.
2. **Tướng** (xong): thẻ thông tin tiếng Việt; chọn tướng vào vị trí ở Tướng Điện (`HD_WorshipHero`), cho lính
   hóa thân (`HD_ChangePawnPortrayal`). Tướng chết: chỉ báo khi sẵn sàng, người chơi chọn lại lính.
3. **Chat** (xong): liên minh, bạn bè, PM. Không có chat thế giới. Chỉ gửi khi người chơi bấm.
4. **Hộp thư**, 5. **Chợ.**

Không làm: hủy hành quân, tự gợi ý ô xây, duyệt đơn liên minh.

## Phần 1: luật đã đối chiếu với engine
- Ô của mình, trống, đúng loại đất, từ cấp 2; tối đa 5 cái mỗi loại + chính sách hiệu ứng 31.
- Nông Trại cần Thành Chính 5 và Kho Lương 3; Xưởng Cưa, Mỏ Đá cần Thành Chính 5 và Kho 3.
- Sản lượng công trình thay cho sản lượng của đất, nên phần tăng thêm = hiệu hai số.
- Thiếu tài nguyên: để dành (công trình khác chờ). Thiếu cấp, hoặc giá vượt sức chứa kho: nâng cái đó trước.
- Hủy công trình trên bản đồ hoặc xây mới: không hoàn. Hủy nâng cấp: hoàn giá của cấp trước đó.
- Hủy trong thành thì giữ lại (`held_builds.json`) tới khi người chơi cho phép, nếu không agent nâng lại ngay.

## Phần 2: luật đã đối chiếu với engine
- Vị trí mở khi Tướng Điện đạt cấp 1, 10, 15, 20. Tướng đã đặt thì không đổi, không chọn lại ở vị trí khác.
- Đặt được khi chiêu mộ được loại lính của tướng, kể cả bức họa chưa tu sửa (không cộng chỉ số, không thao lược).
- Hóa thân: đúng loại lính, đội không hành quân, đội chưa có tướng, tướng còn sống và chưa hóa thân. Agent chỉ nhận
  đội đang rảnh.
- Agent kiểm tra lại trên trạng thái mới nhất ngay trước khi gửi; sai thì báo lý do, không gửi.
- `heroes.json` (agent ghi) cũng là trí nhớ để báo "tướng đã hồi" đúng một lần, kể cả khi agent khởi động lại.
