# 把整本书拖到这个文件夹

支持 `.epub`（最好）、`.pdf`（要能复制文字，扫描版不行）、`.txt`。

**文件名就是这本书的代号**，决定网页文件名和密码 Secret 的名字，用英文/拼音、不要空格：

| 上传的文件 | 密码 Secret 的名字 |
|---|---|
| `etranger.epub` | `ETRANGER_PASSWORD` |
| `petit-prince.pdf` | `PETIT_PRINCE_PASSWORD` |

上传后 GitHub Actions「自动精读笔记」会：拆书 → 识别章节 → 逐页写精读笔记 → 每写完一章就加密发布。
进度在仓库的 **Actions** 页面里看。详细说明见 `src/README.md`。
