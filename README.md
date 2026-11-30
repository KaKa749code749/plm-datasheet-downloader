# PLM 规格书批量下载（无后台版本）

提供两种使用方式：推荐的**桌面版 `main.exe`**，以及保留的 Tampermonkey 用户脚本版。

## 推荐：桌面版 main.exe

直接下载并双击运行：

```text
https://github.com/KaKa749code749/plm-datasheet-downloader/releases/download/v1.0.2-hidden/main.exe
```

重要规则：

- 可执行文件必须保持文件名为 `main.exe`，不要改名。
- 不同程序只用文件夹区分；每个程序单独一个文件夹，里面放一个 `main.exe`。
- 程序不启动后台服务、不监听端口、不需要浏览器访问 `127.0.0.1`。
- 浏览器完全隐藏运行，不会弹出 PLM 页面；会话失效时请在主窗口填写账号密码。

源码和重新打包脚本在 `desktop/` 目录。用 `desktop/build_desktop_exe.bat` 可重新生成 `main.exe`。

### 使用步骤

1. 把 `main.exe` 放进单独文件夹，例如 `PLM规格书下载\main.exe`。
2. 双击运行，弹出原生窗口。
3. 每行输入一个料号；可用 Tab、逗号或竖线追加备注，备注会拼进文件夹名。
4. 选择输出文件夹，保持“只下载规格书”勾选。
5. 点击“开始下载”，完成后到输出文件夹查看按料号分好的 PDF。

## 备用：Tampermonkey 用户脚本

- `index.html`：使用说明页，部署到 GitHub Pages 后作为入口。
- `plm-spec-downloader.user.js`：在已登录的 PLM 页面运行，批量提取规格书 PDF，浏览器内打包为按物料号/备注分文件夹的 ZIP。

GitHub Pages 地址：

```text
https://kaka749code749.github.io/plm-datasheet-downloader/
```

## 本地检查

桌面版源码自检：

```bash
python desktop_gui.py --gui-selftest
python desktop_gui.py --selftest
```

用户脚本语法检查：

```bash
node --check plm-spec-downloader.user.js
```
