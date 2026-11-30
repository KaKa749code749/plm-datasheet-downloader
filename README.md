# PLM 规格书批量下载（无后台版本）

GitHub Pages 静态说明页 + Tampermonkey 用户脚本。

- `index.html`：使用说明页，部署到 GitHub Pages 后作为入口。
- `plm-spec-downloader.user.js`：在已登录的 PLM 页面运行，批量提取规格书 PDF，浏览器内打包为按物料号/备注分文件夹的 ZIP。

## 为什么需要用户脚本

GitHub Pages 是 HTTPS 公网页面，PLM 是内网 HTTP 站点，浏览器的混合内容与 CORS 限制使纯静态页面无法直接读取 PLM。脚本运行在已登录的 PLM 页面中，请求为同源，账号 Cookie 不离开浏览器。

## 本地检查

可用 Node 做语法检查：

```bash
node --check plm-spec-downloader.user.js
```

## 部署

仓库启用 GitHub Pages，Source 选择 `gh-pages` 分支根目录。站点地址：

```text
https://KaKa749code749.github.io/plm-datasheet-downloader/
```
