# LINE Sticker Processor (Multi-Set)

สคริปต์สำหรับตัดแบ่งภาพสติ๊กเกอร์รวม 1 แผ่น (ตาราง 6 คอลัมน์ × 4 แถว) แยกออกเป็นโฟลเดอร์ตามชื่อชุด เพื่อไม่ให้ชุดใหม่เขียนทับชุดเดิม พร้อมลบพื้นหลังสีขาวด้วย **Flood-fill**, เพิ่มขอบสีขาว (**White Stroke**) ให้ข้อความสีดำอ่านชัดใน LINE Dark Mode และปรับขนาดตามมาตรฐาน LINE Creators Market

## โครงสร้างโปรเจกต์

- `sheets/` — วางภาพรวมสติ๊กเกอร์ต้นฉบับหลายๆ ชุดได้เลย (ตั้งชื่อไฟล์ตามชื่อชุด เช่น `set01_chubby_puppy.jpg`, `set02_alien_bunny.jpg`)
- `output_line/<ชื่อชุด>/` — โฟลเดอร์ผลลัพธ์แยกตามชื่อชุด (ชุดละ 26 ไฟล์):
  - `01.png` – `24.png` ขนาด `370 x 320 px` (เว้นขอบ 10 px)
  - `main.png` ขนาด `240 x 240 px` (เว้นขอบ 10 px, สร้างจากรูป `01`)
  - `tab.png` ขนาด `96 x 74 px` (เว้นขอบ 4 px, สร้างจากรูป `01`)
- `output_zip/<ชื่อชุด>_upload.zip` — โฟลเดอร์รวมไฟล์ ZIP พร้อมอัปโหลดขึ้น LINE Creators Market (เก็บไฟล์ PNG ทั้ง 26 ไฟล์โดยตรง ไม่มีโฟลเดอร์ซ้อน และตรวจสอบขนาดไม่เกิน 60 MB)
- `process_stickers.py` — สคริปต์ตัดแบ่ง ลบพื้นหลัง ใส่ขอบขาว จัดขนาด และสร้างไฟล์ ZIP
- `requirements.txt` — ไลบรารีที่ใช้งาน (`pillow`, `numpy`)

## วิธีใช้งานบน Windows (PowerShell)

### 1. เพิ่มชุดสติ๊กเกอร์ใหม่ (ไม่ทับชุดเก่า)
นำภาพตาราง 6×4 ชุดใหม่ไปวางในโฟลเดอร์ `sheets/` (เช่น `sheets\set03_cat.jpg`) แล้วรัน:

```powershell
.\.venv\Scripts\python.exe process_stickers.py
```

สคริปต์จะ **ข้ามชุดที่เคยสร้างไว้แล้วโดยอัตโนมัติ** และสร้างเฉพาะชุดใหม่ลงใน `output_line\<ชื่อไฟล์>\`

### 2. รันเฉพาะไฟล์เดียว หรือระบุชื่อโฟลเดอร์เอง

```powershell
.\.venv\Scripts\python.exe process_stickers.py sheets\set02_alien_bunny.jpg
.\.venv\Scripts\python.exe process_stickers.py path\to\image.png --name my_new_set
```

### 3. สั่งประมวลผลใหม่ทั้งหมด (เขียนทับชุดเดิมและ ZIP เดิม)

```powershell
.\.venv\Scripts\python.exe process_stickers.py --force
```

### 4. สร้างเฉพาะไฟล์ ZIP จากโฟลเดอร์ใน `output_line/` ที่มีอยู่แล้ว

```powershell
.\.venv\Scripts\python.exe process_stickers.py --zip-only
.\.venv\Scripts\python.exe process_stickers.py --zip-only --name set01_chubby_puppy
```

## การปรับแต่งค่า (ใน `process_stickers.py`)

- `BG_TOLERANCE` (ค่าเริ่มต้น `38`): ความเข้มในการลบพื้นหลังสีขาวจากขอบภาพ
- `STICKER_STROKE_PX` (ค่าเริ่มต้น `4.5`): ความหนาขอบสีขาวรอบตัวสติ๊กเกอร์และตัวอักษร
