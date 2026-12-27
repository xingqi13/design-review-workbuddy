# 工程设计文件交叉审查助手

开箱工场 · WorkBuddy · 1.4.0

对照工程说明、图纸和预算，查图签空栏、设备缺项、旧站名、工程量及贷款利息公式。生成带出处的 Excel 和 Markdown。需本机 Python，图面识别另需 OCR 组件，旧 DOC 和 DWG 另需 Windows Word 和 AutoCAD。

[下载原版技能 ZIP](https://github.com/xingqi13/design-review-workbuddy/releases/download/v1.4.0/openbox-design-review-workbuddy-1.4.0.zip) · [版本说明](https://github.com/xingqi13/design-review-workbuddy/releases/tag/v1.4.0) · [运行指南](openbox-design-review/SKILL.md)

## 在 WorkBuddy 中使用

在本地导入上面的技能 ZIP，保留其单层技能目录。也可以从技能市场搜索「工程设计文件交叉审查助手」，上架状态以客户端为准。使用前备好 Python 3.10 或更高版本及相应依赖。

- 核对建设期利息和贷款利息的写法，列出预算公式、计取基数、连续除数和同基数试算结果。
- 检查图纸的图号、出图日期等图签栏位，标明疑似空白的位置，区分缺字和年代冲突。
- 对照图纸、设备清单与预算，找新建设备可能漏列的位置，注明甲供、利旧或另册计价的疑点。

## 用示例试跑

在源码根目录打开终端，建议先激活独立的 Python 虚拟环境。以下命令使用随包虚构数据。重复运行时请使用新的输出位置。

~~~shell
python -m pip install -r requirements.txt
python -B -X utf8 openbox-design-review/scripts/review.py openbox-design-review/examples --out output/demo
~~~

示例中 3 份文件可提取 15 条记录，输出 Excel 和 Markdown，列出 5 条带出处的复核线索。

## 适用范围

图签空栏判断需要可定位的文字和边框。OCR、旧版 DOC 和 DWG 转换另需本机组件和授权，详见运行指南。设备漏列和计费差异须人工核实，不构成审定结论。

请保留原件，只处理有权使用的输入。源码和安装包公开供查阅和下载，权利说明见 [LICENSE](LICENSE)。

## 下载校验

SHA-256 · 5f0a122937883d80603f25a76adcc322ec096d927c01c6d318755d5987532cff
