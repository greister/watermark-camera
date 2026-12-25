# 水印相机（桌面版）

模仿手机「水印相机」App 的桌面工具：把 **拍摄时间 / 经纬度 / 地点** 水印烧录到照片上。

Windows 7 离线可用（Python 3.8 + PySide2/Qt5 + PyInstaller 5.13.2）。

## 功能

- 选择照片（多选）或整个文件夹，自动读取 EXIF 拍摄时间、GPS 经纬度
- 时间 / 经纬度 / 地点可逐张手动修改，支持一键应用到全部
- 实时预览（所见即所得）：5 种格式模板 × 5 种经纬度写法 × 4 种配色 × 4 个位置 × 字号
- 经纬度默认十进制度 `N39.904200°, E116.407400°`（与水印相机 App 一致）
- 烧录结果另存到专门文件夹（默认 `源目录\已加水印`），**原图字节完全不变**
- 输出目录不能与照片所在目录相同（程序直接拒绝）；同批同名文件自动加序号
- 先写临时文件再原子替换，失败不残留半个文件
- 完全离线：不联网、不上传

## 运行

**Python 3.8（Win7 兼容栈，推荐）**：

```bash
pip install -r requirements.txt
python -m watermark_camera
```

**Python 3.9+（现代系统）**：`PySide2==5.15.2.1` 不支持 3.9+，请改用 PySide6：

```bash
pip install Pillow piexif PySide6
python -m watermark_camera
```

GUI 层 PySide2 优先、PySide6 兜底；核心层（`core.py` / `geo.py`）只依赖 Pillow 与 piexif。

## 测试

```bash
pip install -r requirements-dev.txt
python -m pytest tests/ -v
```

核心逻辑（`watermark_camera/core.py`）不依赖 Qt，可在无显示器的 CI 环境完整测试。

## 从源码构建 Win7 兼容 exe

需要 Python 3.8（官方最后一个支持 Win7 的版本）：

```bash
pip install PyInstaller==5.13.2
pyinstaller --noconfirm --clean --onefile --windowed --name 水印相机 --hidden-import piexif \
  --add-data "watermark_camera/china_places.json:." \
  --add-data "watermark_camera/china_streets.json.gz:." \
  --add-data "watermark_camera/china_villages.json.gz:." \
  watermark_camera/__main__.py
```

推送 `v*` 标签会自动触发 GitHub Actions 构建并发布 Release。

## 技术要点（踩坑记录）

- **Win7 兼容栈**：Python 3.8 + PySide2 5.15.2 + PyInstaller 5.13.2。Python 3.9+ 的运行时依赖 `api-ms-win-core-path-l1-1-0.dll`（Win8+ 独有），Win7 上必然报「缺失」。
- **QImage 借用内存**：`QImage(img.tobytes(), ...)` 中临时 bytes 表达式结束即被回收，`.copy()` 可能复制已失效内存 → 打包版白屏。必须先局部变量持有。
- **切图数据保留**：`setText` 逐个触发 `textChanged` 回写，加载期间需 `_loading` 标志屏蔽。
- **PyInstaller 中文路径**：venv/workpath 含中文时 Qt hook 会把路径编码成 `????` 导致打包失败，必须纯英文路径全新 venv。
- **缩略图缓存**：带内存预算的 LRU（约 256MB），导入数千张也不会内存耗尽。

## 版权与制作者

- **制作者**：greister
- **版权**：Copyright (c) 2026 greister
- **许可证**：MIT License（见 [LICENSE](LICENSE)），可自由使用、修改与分发，请保留版权声明
- **数据来源**：PyGeoCN（区县级边界）、国家统计局 2023 行政区划代码（乡镇街道 / 村社区）

软件内「关于」按钮可查看完整的版权 / 制作者 / 许可证 / 技术栈信息。

## License

MIT
