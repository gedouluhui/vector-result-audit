# Vector Result Audit：向量检索结果与回归验收

检查真实检索结果里的重复／未知ID、过滤外数据、距离编码错误、缺失分数、排序错误，以及两次运行的逐查询退化。核心零第三方运行时依赖，不要API key，不下载模型，报告全部在本地。

## 先跑起来

Python3.10+，源码目录执行：

```sh
python -m pip install .
vector-audit demo --out audit-demo
vector-audit check audit-demo/broken.json --json findings.json --html findings.html
```

打开HTML。故意错误样例返回1是预期结果。退出0=声明检查通过；1=发现合同违规／预算不达标／回归；2=输入不可比、预算超限或输出错误。

## v0.2新增的实际用途

- **真实库入口**：Faiss和Qdrant的结果转换，不猜ID、不偷偷去重或重排。Faiss平方L2与Qdrant普通L2明确区分，-1占位保留原位置。
- **两次运行比较**：`vector-audit compare before.json after.json --html regression.html`。先证明语料、查询、资格、metric/k和策略相同，再比较；不静默取交集，不让平均提升掩盖单查询退化。
- **显式验收意图**：`require_scores`要求非占位行有分数；`require_sorted`检查参考排名顺序与尾部padding，默认均false以兼容旧输入。
- **直接定位证据**：报告列出缺失的严格更近邻居ID、完整数值、查询／行锚点和score已查／缺失数量。
- **数值与I/O修复**：cosine分数不再经1−距离反算丢失微小值；缩放归一化支持次正规数；计算预算在语料复制前拒绝；stdout追加到输入的别名被拦截，断管道返回2不冒充通过。

三个邻居距离0、1、1，要top2却返回后两个，召回是0.5而非1；另一种合法边界并列项不能被误报成缺失。

## 采集清单与证据晋升

无pytest依赖时也可创建精确字节绑定的采集清单；只有PASS制品且当前输入仍匹配时才允许晋升：

```sh
vector-audit capture-manifest before.json after.json capture-manifest.json \
  --baseline-capture-id run-1 --candidate-capture-id run-2 \
  --captured-at 2026-01-01T00:00:00Z --producer capture-job
python -m pytest -p vector_result_audit.pytest_plugin \
  --retrieval-manifest capture-manifest.json --retrieval-artifact-dir gate-evidence -q
vector-audit promote gate-evidence/retrieval-regression.json \
  --manifest capture-manifest.json --out promoted-evidence
```

Python API为`capture_manifest`／`create_capture_manifest`和`promote_artifact`／`promote`。两侧capture元数据可独立提供，时间必须带时区；清单及parameters不得含向量。路径为可移植相对路径，输入／输出别名和不可比上下文均拒绝。晋升重新读取并核验manifest、baseline、candidate和完整比较证据；制品、清单或任一快照改动一个字节都会ERROR／退出2，不会静默刷新。晋升从已核验证据重新生成无向量JSON与转义HTML，并写入`promotion.json`，不复制不可信制品原文。三个文件各自原子写，不是跨文件事务。

## 运行真实库对照

独立Python3.12环境中：

```sh
python -m pip install -r integrations/requirements.txt
python -m unittest discover -s integrations -v
python -m examples.engine_capture --out engine-demo
```

示例实际运行Faiss CPU IndexFlat及Qdrant-client内存模式，生成可比的baseline/candidate和报告。错误是明确标注的人工导出／应用层错误注入；不伪装上游数据库漏洞。**Qdrant本地模式不等于服务器验证，IndexFlat不等于ANN性能验证。** 详见[集成说明](docs/integrations.md)。

## 不夸大的边界

资格名单和快照由调用方提供，工具不证明ACL实现、最新性、完整性、语义相关性或RAG答案质量。空资格集recall是N/A；未设置min_recall的PASS不保证召回质量；score缺失默认仍是未核验。

v0.2报告schema为2，输入schema仍为1。cosine按负的直接相似度排名，display distance仍是1−similarity；两者不混用，score容差不合并名次。不是实数精确证明。

CLI输入默认32MiB，n×q×d预算500万，累计结果1万行，总查询＋结果＋参考证据2万行；compare两侧分别限额，不是全进程RSS保证。输出文件／stdout都不能指向输入，但shell的 `>` 会在程序启动前截断文件，工具无法倒退恢复。详细安全边界见[英文README](README.md)和[合同](docs/contract.md)。

核心及集成测试、错误注入和实际制品均须真实验证；发布后的远程CI以真实回执为准。没有宣称世界第一、算法首创、已有外部用户或固定Star数量。MIT许可，AI辅助工程实现。

## 快速开始与支持状态

### 问题
在密集向量检索导出和前后对比演变成 RAG 回归之前，发现损坏的导出与不可比的实验。

### 安装
```sh
python -m pip install .
```

### 成功命令
```sh
vector-audit demo --out audit-demo && vector-audit check audit-demo/clean.json
```
预期：干净快照满足声明的检查；退出码 0。

### 故意失败命令
```sh
vector-audit check audit-demo/broken.json
```
预期：合成损坏快照产生发现；退出码 1。

### 证据与覆盖边界
证据包括核心子进程测试、独立 Fraction/最优集合 oracle、变异检查、干净包安装，以及单独固定版本的 Faiss/Qdrant 集成运行。覆盖范围限于声明的离线快照契约；不能证明导出完整性、ACL 正确性、嵌入相关性、ANN 质量或生产性能。

### 支持状态
版本 0.2.4 支持 Python 3.10+。核心无运行时依赖；可选引擎集成使用独立固定版本环境。文档中的分发路径是源码或 GitHub Release 资产，不声称已发布到 PyPI。维护为尽力而为，不提供 SLA。

### 限制
CLI 默认输入上限为 32 MiB，并有明确的标量与行数预算。稀疏、混合、多向量、重排检索、量化分数认证和在线服务行为不在范围内。报告可能包含 ID、分数与发现，分享前需审查。
