# API 迭代 2：压力集失败分析

仅按事件里的首次结果和终态分类统计。stress 集不属于 holdout，也不并入 holdout 指标。若 adapter_error / OUTPUT_JSON_INVALID 导致没有可解码 payload，字段 FN 反映整份 JSON 无法解析，并不表示模型逐项漏掉了这些字段；响应正文不会被保存。

## 改进前

### B1

完成 360/360；首轮未通过 0；最终失败 0；解析字段错值运行 0。
首轮失败类别：无
最终失败类别：无
解析字段差异：无
安全 API 错误：无

### B2

完成 360/360；首轮未通过 0；最终失败 0；解析字段错值运行 0。
首轮失败类别：无
最终失败类别：无
解析字段差异：无
安全 API 错误：无

### B3

完成 360/360；首轮未通过 1；最终失败 0；解析字段错值运行 1。
首轮失败类别：adapter_error=1
最终失败类别：无
解析字段差异：tasks(FP=0,FN=12,运行=1), duration(FP=0,FN=12,运行=1), eligible_resources(FP=0,FN=12,运行=1), predecessors(FP=0,FN=42,运行=1), due_time(FP=0,FN=12,运行=1), hard_deadline(FP=0,FN=12,运行=1), horizon(FP=0,FN=1,运行=1), resources(FP=0,FN=3,运行=1), weight(FP=0,FN=12,运行=1)
安全 API 错误：OUTPUT_JSON_INVALID=1

示例 stress-00700031 repeat=9 T1.duration：期望 3，输出 None。

## 改进后

### B1

完成 360/360；首轮未通过 7；最终失败 7；解析字段错值运行 7。
首轮失败类别：adapter_error=7
最终失败类别：adapter_error=7
解析字段差异：tasks(FP=0,FN=84,运行=7), duration(FP=0,FN=84,运行=7), eligible_resources(FP=0,FN=84,运行=7), predecessors(FP=0,FN=294,运行=7), due_time(FP=0,FN=84,运行=7), hard_deadline(FP=0,FN=84,运行=7), horizon(FP=0,FN=7,运行=7), resources(FP=0,FN=21,运行=7), weight(FP=0,FN=84,运行=7)
安全 API 错误：SSE_NOT_COMPLETED=7

示例 stress-00700031 repeat=0 T1.duration：期望 3，输出 None。

### B2

完成 360/360；首轮未通过 0；最终失败 0；解析字段错值运行 0。
首轮失败类别：无
最终失败类别：无
解析字段差异：无
安全 API 错误：TOTAL_TIMEOUT=1

### B3

完成 360/360；首轮未通过 0；最终失败 0；解析字段错值运行 0。
首轮失败类别：无
最终失败类别：无
解析字段差异：无
安全 API 错误：无

## 假设与观察

本轮只实施一个迭代改动：after 提示词增加结构化 JSON 对象骨架和完整性自检，动机与结果见 summary.md。改进前观察到的唯一首轮失败是 OUTPUT_JSON_INVALID，B3 修复成功；due_time / hard_deadline 确定性后校验两阶段均启用，不将其误记为本轮新改动。未改善或退化的条件保留在对比表中。

