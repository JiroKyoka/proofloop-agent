# API 迭代 3：压力集失败分析

迭代3只在完整 SSE 后尝试 JSON 打捞；SSE_NOT_COMPLETED、超时和其他传输错误不会进入打捞。响应正文不落盘。

## 迭代2 改进前（prompt v2）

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

## 迭代2 改进后（prompt v3，无打捞）

### B1

完成 360/360；首轮未通过 7；最终失败 7；解析字段错值运行 7。
首轮失败类别：adapter_error=7
最终失败类别：adapter_error=7
解析字段差异：tasks(FP=0,FN=84,运行=7), duration(FP=0,FN=84,运行=7), eligible_resources(FP=0,FN=84,运行=7), predecessors(FP=0,FN=294,运行=7), due_time(FP=0,FN=84,运行=7), hard_deadline(FP=0,FN=84,运行=7), horizon(FP=0,FN=7,运行=7), resources(FP=0,FN=21,运行=7), weight(FP=0,FN=84,运行=7)
安全 API 错误：SSE_NOT_COMPLETED=7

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

## 迭代3（prompt v3 + 确定性 JSON 打捞）

### B1

完成 360/360；首轮未通过 6；最终失败 6；解析字段错值运行 6。
首轮失败类别：adapter_error=6
最终失败类别：adapter_error=6
解析字段差异：tasks(FP=0,FN=70,运行=6), duration(FP=0,FN=70,运行=6), eligible_resources(FP=0,FN=70,运行=6), predecessors(FP=0,FN=254,运行=6), due_time(FP=0,FN=70,运行=6), hard_deadline(FP=0,FN=70,运行=6), horizon(FP=0,FN=6,运行=6), resources(FP=0,FN=19,运行=6), weight(FP=0,FN=70,运行=6)
安全 API 错误：HTTP_429=1, RESPONSE_FAILED=2, SSE_NOT_COMPLETED=3, TOTAL_TIMEOUT=15

### B2

完成 360/360；首轮未通过 2；最终失败 0；解析字段错值运行 2。
首轮失败类别：adapter_error=2
最终失败类别：无
解析字段差异：tasks(FP=0,FN=20,运行=2), duration(FP=0,FN=20,运行=2), eligible_resources(FP=0,FN=20,运行=2), predecessors(FP=0,FN=50,运行=2), due_time(FP=0,FN=20,运行=2), hard_deadline(FP=0,FN=20,运行=2), horizon(FP=0,FN=2,运行=2), resources(FP=0,FN=8,运行=2), weight(FP=0,FN=20,运行=2)
安全 API 错误：HTTP_429=1, SSE_NOT_COMPLETED=2, TOTAL_TIMEOUT=10

### B3

完成 360/360；首轮未通过 0；最终失败 0；解析字段错值运行 0。
首轮失败类别：无
最终失败类别：无
解析字段差异：无
安全 API 错误：TOTAL_TIMEOUT=3

## 打捞观察

迭代3打捞触发 6 次、成功 6 次；按 HTTP 尝试计触发率 0.54%
按条件触发/成功：B1 0/0；B2 3/3；B3 3/3
若触发或成功计数为零，表示真实 stress 请求未产生可打捞的完整 JSON 格式错误；这不证明实现对未观察到的畸形输出无效。迭代2 after 的 7 次 SSE_NOT_COMPLETED 不能由本逻辑恢复。

