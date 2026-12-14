"""Resumable, bounded-concurrency real API holdout baseline runner.

The sample, conditions, and metric definitions are preregistered in
docs/api_evaluation_protocol.md. This module writes only safe event metadata;
the adapter owns the API key and never returns response bodies on transport
errors.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import statistics
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from src.agent_adapter import AdapterResponse, OpenMindsAdapter
from src.evaluator import load_cases, parsing_metrics
from src.repair_controller import run as run_controller

INPUT = Path('examples/cases_s3_final_1200.jsonl')
OUTPUT = Path('results/api_baseline')
INPUT_SHA256 = '2f33877a27ddf0532e0b42baec464f824f6becdb9ca0acb1ebb0c0b2c58e0d3b'
SAMPLE_SEEDS = (
    200007, 200051, 200109, 200135, 200147, 200163, 200229, 200350,
    200374, 200409, 200417, 200429, 200439, 200447, 200458, 200465,
    200469, 200494, 200495, 200548, 200549, 200609, 200620, 200645,
    200763, 200872, 200901, 200926, 200997, 201003, 201015, 201021,
    201105, 201141, 201178, 201190,
)
CONDITIONS = {
    'B1': {'max_repairs': 0, 'skills': ()},
    'B2': {'max_repairs': 2, 'skills': ()},
    'B3': {'max_repairs': 2, 'skills': ()},
}
REPEATS = tuple(range(10))
_write_lock = threading.Lock()


def _sample(path: Path = INPUT) -> list[dict[str, Any]]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != INPUT_SHA256:
        raise ValueError('registered input digest mismatch')
    cases = load_cases(path)
    by_seed = {case['seed']: case for case in cases
               if case.get('split') == 'holdout'}
    if len(by_seed) != 600 or set(SAMPLE_SEEDS) - by_seed.keys():
        raise ValueError('registered holdout sample is unavailable')
    selected = [by_seed[seed] for seed in SAMPLE_SEEDS]
    feasible = sum(case['oracle_status'] == 'OPTIMAL' for case in selected)
    infeasible = sum(case['oracle_status'] == 'PROVEN_INFEASIBLE' for case in selected)
    if (feasible, infeasible) != (28, 8):
        raise ValueError('registered sample strata do not match')
    if any(not case.get('utterances') or case['utterances'][0].get('template_id') != 'nl_v1_a'
           for case in selected):
        raise ValueError('first registered utterance unavailable')
    return selected


def _retryable(error: str | None) -> bool:
    if error in {'NETWORK_ERROR', 'TOTAL_TIMEOUT'}:
        return True
    if error and error.startswith('HTTP_'):
        try:
            status = int(error[5:])
        except ValueError:
            return False
        return status == 429 or 500 <= status <= 599
    return False


class RetryingAdapter:
    """Retry only transient failures; retain safe error labels and attempt counts."""

    model = 'gpt-6.1-sol'

    def __init__(self, retry_limit: int) -> None:
        self.retry_limit = retry_limit
        self.calls = 0
        self.retry_errors: list[str] = []
        self.api_errors: list[str] = []

    def parse(self, request: Any) -> AdapterResponse:
        started = time.perf_counter()
        response: AdapterResponse | None = None
        for attempt in range(self.retry_limit + 1):
            self.calls += 1
            response = OpenMindsAdapter().parse(request)
            if response.error:
                self.api_errors.append(response.error)
            if not _retryable(response.error) or attempt >= self.retry_limit:
                break
            self.retry_errors.append(response.error or 'UNKNOWN')
            time.sleep(min(2 ** attempt, 4))
        assert response is not None
        return AdapterResponse(
            payload=response.payload, model=response.model,
            elapsed_seconds=time.perf_counter() - started,
            input_tokens=response.input_tokens, output_tokens=response.output_tokens,
            error=response.error, injections=response.injections,
            json_salvage_triggered=response.json_salvage_triggered,
            json_salvage_succeeded=response.json_salvage_succeeded,
        )


def _key(case_id: str, condition: str, repeat: int) -> tuple[str, str, int]:
    return case_id, condition, repeat


def _load_completed(events_path: Path) -> set[tuple[str, str, int]]:
    completed: set[tuple[str, str, int]] = set()
    if not events_path.exists():
        return completed
    with events_path.open(encoding='utf-8') as handle:
        for line in handle:
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get('event_status') == 'completed':
                completed.add(_key(event['case_id'], event['condition'], event['repeat']))
    return completed


def _execute(case: dict[str, Any], condition: str, repeat: int, phase: str,
             retry_limit: int) -> dict[str, Any]:
    config = CONDITIONS[condition]
    adapter = RetryingAdapter(retry_limit)
    try:
        result = run_controller(
            case, case['utterances'][0], adapter,
            max_repairs=config['max_repairs'], skills=config['skills'],
        )
        parsed = parsing_metrics(case['original_constraints'], result['trace'][0].get('payload'))
        optimal = case.get('oracle_status') == 'OPTIMAL'
        objective = result.get('objective')
        oracle = case.get('optimal_value')
        gap = ((objective - oracle) / oracle if optimal and result.get('final_plan_valid')
               and isinstance(objective, (int, float)) and isinstance(oracle, (int, float)) and oracle > 0
               else None)
        result.update(parse_tp=parsed['parse_tp'], parse_fp=parsed['parse_fp'],
                      parse_fn=parsed['parse_fn'], parse_f1=parsed['parse_f1'],
                      objective_gap=gap, api_calls=adapter.calls)
        trace = result.get('trace', [])
        first = trace[0] if trace else {}
        final = trace[-1] if trace else {}
        token_rows = [row for row in trace
                      if isinstance(row.get('input_tokens'), int)
                      and isinstance(row.get('output_tokens'), int)]
        observed_input = sum(row['input_tokens'] for row in token_rows)
        observed_output = sum(row['output_tokens'] for row in token_rows)
        usage_complete = (len(token_rows) == len(trace) and adapter.calls == len(trace)
                          and bool(trace))
        salvage_triggered = sum(bool(row.get('json_salvage_triggered')) for row in trace)
        salvage_succeeded = sum(bool(row.get('json_salvage_succeeded')) for row in trace)
        event = {
            'event_status': 'completed', 'phase': phase, 'case_id': case['case_id'],
            'seed': case['seed'], 'feasibility': case['feasibility'],
            'condition': condition, 'repeat': repeat, 'template_id': case['utterances'][0]['template_id'],
            'max_repairs': config['max_repairs'], 'skill_count': len(config['skills']),
            'first_failure_category': first.get('failure_category'),
            'first_error_codes': sorted({str(v.get('code')) for v in first.get('violations', [])}),
            'final_failure_category': final.get('failure_category'),
            'final_error_codes': sorted({str(v.get('code')) for v in final.get('violations', [])}),
            'retry_errors': adapter.retry_errors, 'api_errors': adapter.api_errors,
            'usage_complete': usage_complete, 'http_attempts': adapter.calls,
            'first_pass': result.get('first_pass', False), 'final_pass': result.get('final_pass', False),
            'first_plan_valid': result.get('first_plan_valid', False),
            'final_plan_valid': result.get('final_plan_valid', False),
            'repair_rounds': result.get('repair_rounds', 0),
            'repair_success': result.get('repair_success', False),
            'parse_tp': result['parse_tp'], 'parse_fp': result['parse_fp'],
            'parse_fn': result['parse_fn'], 'parse_f1': result['parse_f1'],
            'objective': result.get('objective'), 'oracle_optimal_value': oracle,
            'objective_gap': gap, 'latency_seconds': result.get('latency_seconds'),
            'input_tokens': observed_input if token_rows else None,
            'output_tokens': observed_output if token_rows else None,
            'api_calls': adapter.calls, 'trace': trace,
            'json_salvage_triggered': salvage_triggered,
            'json_salvage_succeeded': salvage_succeeded,
        }
        return event
    except Exception:
        # Never serialize exception text: transport exceptions may contain headers.
        return {
            'event_status': 'completed', 'phase': phase, 'case_id': case['case_id'],
            'seed': case['seed'], 'feasibility': case['feasibility'],
            'condition': condition, 'repeat': repeat, 'template_id': case['utterances'][0]['template_id'],
            'max_repairs': config['max_repairs'], 'skill_count': len(config['skills']),
            'runner_error': 'RUNNER_ERROR', 'first_failure_category': 'runner_error',
            'final_failure_category': 'runner_error', 'first_error_codes': ['RUNNER_ERROR'],
            'final_error_codes': ['RUNNER_ERROR'], 'retry_errors': adapter.retry_errors,
            'api_errors': adapter.api_errors, 'usage_complete': False,
            'http_attempts': adapter.calls, 'api_calls': adapter.calls,
            'first_pass': False, 'final_pass': False, 'first_plan_valid': False,
            'final_plan_valid': False, 'repair_rounds': 0, 'repair_success': False,
            'parse_tp': 0, 'parse_fp': 0, 'parse_fn': 0, 'parse_f1': None,
            'objective': None, 'oracle_optimal_value': case.get('optimal_value'),
            'objective_gap': None, 'latency_seconds': None, 'input_tokens': None,
            'output_tokens': None, 'trace': [], 'json_salvage_triggered': 0,
            'json_salvage_succeeded': 0,
        }


def _append(event: dict[str, Any], path: Path) -> None:
    encoded = json.dumps(event, ensure_ascii=False, separators=(',', ':'))
    with _write_lock:
        with path.open('a', encoding='utf-8') as handle:
            handle.write(encoded + '\n')
            handle.flush()
            os.fsync(handle.fileno())


def _mean_std(values: list[float]) -> tuple[float | None, float | None]:
    if not values:
        return None, None
    return statistics.fmean(values), statistics.stdev(values) if len(values) > 1 else None


def _usage_complete(event: dict[str, Any]) -> bool:
    if 'usage_complete' in event:
        return bool(event['usage_complete'])
    trace = event.get('trace', [])
    return bool(trace) and event.get('api_calls') == len(trace) and all(
        isinstance(row.get('input_tokens'), int) and isinstance(row.get('output_tokens'), int)
        for row in trace
    )


def _summary(events_path: Path, out: Path) -> None:
    events = []
    if events_path.exists():
        with events_path.open(encoding='utf-8') as handle:
            events = [json.loads(line) for line in handle if line.strip()]
    latest: dict[tuple[str, str, int], dict[str, Any]] = {}
    for event in events:
        if event.get('event_status') == 'completed':
            latest[_key(event['case_id'], event['condition'], event['repeat'])] = event
    metrics = ('parse_f1', 'first_pass', 'final_pass', 'objective_gap', 'repair_success',
               'latency_seconds', 'api_calls', 'input_tokens', 'output_tokens', 'tokens_per_success')
    rows: list[dict[str, Any]] = []
    by_condition: dict[str, list[dict[str, Any]]] = {}
    for condition in CONDITIONS:
        condition_events = sorted((e for (_, c, _), e in latest.items() if c == condition),
                                  key=lambda e: (e['repeat'], e['seed']))
        by_condition[condition] = condition_events
        for metric in metrics:
            repeat_values: list[float] = []
            repeat_n: list[int] = []
            for repeat in REPEATS:
                subset = [e for e in condition_events if e['repeat'] == repeat]
                if not subset:
                    continue
                metric_n = len(subset)
                if metric == 'parse_f1':
                    tp = sum(e.get('parse_tp', 0) for e in subset)
                    fp = sum(e.get('parse_fp', 0) for e in subset)
                    fn = sum(e.get('parse_fn', 0) for e in subset)
                    denom = 2 * tp + fp + fn
                    value = 2 * tp / denom if denom else None
                elif metric == 'objective_gap':
                    vals = [e['objective_gap'] for e in subset if e.get('objective_gap') is not None]
                    value = statistics.fmean(vals) if vals else None
                    metric_n = len(vals)
                elif metric == 'tokens_per_success':
                    vals = [e['input_tokens'] + e['output_tokens'] for e in subset
                            if e.get('final_pass') and isinstance(e.get('input_tokens'), int)
                            and isinstance(e.get('output_tokens'), int)
                            and _usage_complete(e)]
                    value = statistics.fmean(vals) if vals else None
                    metric_n = len(vals)
                elif metric == 'repair_success' and condition == 'B1':
                    value = None
                    metric_n = 0
                elif metric == 'repair_success':
                    eligible = [e for e in subset if not e.get('first_pass')
                                and e.get('repair_rounds', 0) > 0]
                    value = (sum(bool(e.get('repair_success')) for e in eligible) / len(eligible)
                             if eligible else None)
                    metric_n = len(eligible)
                elif metric in {'input_tokens', 'output_tokens'}:
                    vals = [e[metric] for e in subset if _usage_complete(e)
                            and isinstance(e.get(metric), int)]
                    value = statistics.fmean(vals) if vals else None
                    metric_n = len(vals)
                else:
                    vals = [float(e[metric]) for e in subset if isinstance(e.get(metric), (int, float, bool))
                            and e.get(metric) is not None]
                    value = statistics.fmean(vals) if vals else None
                    metric_n = len(vals)
                if value is not None:
                    repeat_values.append(float(value))
                    repeat_n.append(metric_n)
            mean, std = _mean_std(repeat_values)
            rows.append({'condition': condition, 'metric': metric, 'mean': mean,
                         'std': std, 'repeat_count': len(repeat_values),
                         'mean_cases_per_repeat': statistics.fmean(repeat_n) if repeat_n else 0})

    csv_path = out / 'summary.csv'
    tmp_path = out / 'summary.csv.tmp'
    with tmp_path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=('condition', 'metric', 'mean', 'std',
                                                    'repeat_count', 'mean_cases_per_repeat'))
        writer.writeheader()
        writer.writerows(rows)
    tmp_path.replace(csv_path)

    lines = ['# API 实测基线摘要', '',
             '这是固定 holdout 子集（36 例，28 可行 / 8 无解），不是完整 600 例 holdout 的总体估计。',
             '数据只来自本次真实 OpenMinds API 请求；mock 数字仍见 README 离线表，不并入此处。', '',
             '| 条件 | 完成 / 计划 | 解析 F1 | 首轮通过率 | 最终通过率 | 目标差距 | 修复成功率 | 延迟秒 | API 调用/例 | input token/例 | output token/例 | token/成功例 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    fail_lines = ['# API 基线失败分析', '',
                  '仅统计已完成终态事件；失败分类保留失败条件与样本规模，不把失败补齐为成功。', '']
    for condition, condition_events in by_condition.items():
        counts = {repeat: sum(e['repeat'] == repeat for e in condition_events) for repeat in REPEATS}
        metric_values = {r['metric']: (r['mean'], r['std']) for r in rows if r['condition'] == condition}
        def fmt(name: str, percent: bool = False) -> str:
            val, sd = metric_values.get(name, (None, None))
            if val is None:
                return 'NA'
            if percent:
                return f'{val * 100:.2f}%' + (f' ± {sd * 100:.2f}pp' if sd is not None else '')
            return f'{val:.4f}' + (f' ± {sd:.4f}' if sd is not None else '')
        plan = 36 * len(REPEATS)
        lines.append('| ' + ' | '.join((condition, f"{len(condition_events)}/{plan}",
            fmt('parse_f1'), fmt('first_pass', True), fmt('final_pass', True),
            fmt('objective_gap', True), ('NA' if condition == 'B1' else fmt('repair_success', True)),
            fmt('latency_seconds'), fmt('api_calls'), fmt('input_tokens'), fmt('output_tokens'),
            fmt('tokens_per_success'))) + ' |')
        failed = [e for e in condition_events if not e.get('final_pass')]
        initial_failures = [e for e in condition_events if not e.get('first_pass')]
        parse_types: dict[str, int] = {}
        first_codes: dict[str, int] = {}
        final_codes: dict[str, int] = {}
        repair_patterns: dict[str, int] = {}
        safe_api_errors: dict[str, int] = {}
        for event in condition_events:
            for err in event.get('api_errors', event.get('retry_errors', [])):
                safe_api_errors[err] = safe_api_errors.get(err, 0) + 1
        for event in initial_failures:
            category = event.get('first_failure_category') or 'unknown'
            parse_types[category] = parse_types.get(category, 0) + 1
            for code in event.get('first_error_codes', []):
                first_codes[code] = first_codes.get(code, 0) + 1
        for event in failed:
            category = event.get('first_failure_category') or 'unknown'
            pattern = f"{category} -> {event.get('final_failure_category') or 'unknown'}"
            repair_patterns[pattern] = repair_patterns.get(pattern, 0) + 1
            for code in event.get('final_error_codes', []):
                final_codes[code] = final_codes.get(code, 0) + 1
        fail_lines.extend([f'## {condition}', '',
                           f"完成 {len(condition_events)}/{plan}；最终失败 {len(failed)}。",
                           f"每个重复完成数：{', '.join(f'{r}:{counts[r]}' for r in REPEATS)}。",
                           '', '解析/首轮错误类型：' + (', '.join(f'{k}={v}' for k, v in sorted(parse_types.items())) or '无'),
                           '首轮解析/校验错误码：' + (', '.join(f'{k}={v}' for k, v in sorted(first_codes.items())) or '无'),
                           '修复失败模式：' + (', '.join(f'{k}={v}' for k, v in sorted(repair_patterns.items())) or '无'),
                           '最终失败错误码：' + (', '.join(f'{k}={v}' for k, v in sorted(final_codes.items())) or '无'),
                           '有限重试观察到的安全 API 错误：' + (', '.join(f'{k}={v}' for k, v in sorted(safe_api_errors.items())) or '无'), ''])
    total_done = len(latest)
    total_planned = 36 * 3 * 10
    total_calls = sum(e.get('api_calls', 0) for e in latest.values())
    all_tokens_in = [e['input_tokens'] for e in latest.values() if isinstance(e.get('input_tokens'), int)]
    all_tokens_out = [e['output_tokens'] for e in latest.values() if isinstance(e.get('output_tokens'), int)]
    status_path = out / 'run_status.json'
    blocked_note = ''
    if status_path.exists():
        status = json.loads(status_path.read_text(encoding='utf-8'))
        if status.get('blocked'):
            blocked_note = f"本轮提前停止：{status.get('reason')}；停止时未完成待运行项 {status.get('pending_at_stop')}。"
    lines.extend(['', f'已完成 {total_done}/{total_planned}（{total_done / total_planned:.1%}）；实际 HTTP 请求尝试 {total_calls}。',
                  blocked_note,
                  f"有完整 usage 的案例运行：{sum(_usage_complete(e) for e in latest.values())}/{total_done}。",
                  f"已观测 input/output token 合计：{sum(all_tokens_in) if all_tokens_in else 'NA'} / {sum(all_tokens_out) if all_tokens_out else 'NA'}。",
                  '统计先在每个 repeat 内跨案例汇总，再对已观测 repeat 报均值和样本标准差。',
                  '目标差距只对最终有效排程且 oracle 为 OPTIMAL 的案例计算。',
                  'token/成功例只使用 input 与 output usage 均完整的成功案例。'])
    (out / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (out / 'failure_analysis.md').write_text('\n'.join(fail_lines) + '\n', encoding='utf-8')


def run(phase: str, *, workers: int = 8, retry_limit: int = 2) -> dict[str, int]:
    if phase not in {'pilot', 'full'}:
        raise ValueError('phase must be pilot or full')
    if not 1 <= workers <= 8:
        raise ValueError('workers must be in [1, 8]')
    if not 0 <= retry_limit <= 2:
        raise ValueError('retry_limit must be in [0, 2]')
    if not os.environ.get('OPENMINDS_API_KEY'):
        raise RuntimeError('OPENMINDS_API_KEY is not set')
    selected = _sample()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    events_path = OUTPUT / 'events.jsonl'
    completed = _load_completed(events_path)
    if phase == 'pilot':
        cases = selected[:2]
        conditions = tuple(CONDITIONS)
        repeats = (0,)
    else:
        cases = selected
        conditions = tuple(CONDITIONS)
        repeats = REPEATS
    jobs = [(case, condition, repeat) for case in cases for condition in conditions
            for repeat in repeats
            if _key(case['case_id'], condition, repeat) not in completed]
    print(f'phase={phase} pending={len(jobs)} completed={len(completed)} workers={workers}', flush=True)
    newly_completed = 0
    blocked_reason = None
    job_iter = iter(jobs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        active = {}
        for _ in range(min(workers, len(jobs))):
            case, condition, repeat = next(job_iter)
            active[pool.submit(_execute, case, condition, repeat, phase, retry_limit)] = (case, condition, repeat)
        systemic_streak = 0
        while active:
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                active.pop(future)
                event = future.result()
                _append(event, events_path)
                newly_completed += 1
                errors = event.get('api_errors', [])
                systemic = (not event.get('final_pass') and any(
                    err in {'NETWORK_ERROR', 'TOTAL_TIMEOUT', 'HTTP_429'}
                    or (err.startswith('HTTP_') and err[5:].isdigit() and 500 <= int(err[5:]) <= 599)
                    for err in errors))
                systemic_streak = systemic_streak + 1 if systemic else 0
                if systemic_streak >= 8:
                    blocked_reason = '8 consecutive terminal case runs failed after transient API errors'
            if newly_completed % 36 == 0 or (newly_completed and newly_completed == len(jobs)):
                print(f'phase={phase} newly_completed={newly_completed}/{len(jobs)}', flush=True)
            while not blocked_reason and len(active) < workers:
                try:
                    case, condition, repeat = next(job_iter)
                except StopIteration:
                    break
                active[pool.submit(_execute, case, condition, repeat, phase, retry_limit)] = (case, condition, repeat)
    if blocked_reason:
        (OUTPUT / 'run_status.json').write_text(json.dumps({
            'phase': phase, 'blocked': True, 'reason': blocked_reason,
            'newly_completed': newly_completed, 'pending_at_stop': len(jobs) - newly_completed,
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(f'phase={phase} stopped_early={blocked_reason}', flush=True)
    elif phase == 'full':
        (OUTPUT / 'run_status.json').write_text(json.dumps({
            'phase': phase, 'blocked': False, 'newly_completed': newly_completed,
            'total_completed': len(_load_completed(events_path)),
        }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    _summary(events_path, OUTPUT)
    return {'newly_completed': newly_completed, 'total_completed': len(_load_completed(events_path)),
            'api_calls': sum(json.loads(line).get('api_calls', 0) for line in events_path.read_text(encoding='utf-8').splitlines() if line.strip())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('pilot', 'full'), required=True)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--retry-limit', type=int, default=2,
                        help='extra retries after the first request; maximum 2')
    args = parser.parse_args()
    result = run(args.phase, workers=args.workers, retry_limit=args.retry_limit)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
