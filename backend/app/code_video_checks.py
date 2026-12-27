"""Keep HyperFrames diagnostics independent of short-lived candidate builds."""
import json

from .code_video_contracts import CheckReport, CheckIssue, Failure
from .code_video_projects import atomic_write


def _read_check(build):
    # Each check starts in a new directory. Never follow a path printed by a subprocess.
    folder = build / '.hyperframes' / 'artifacts' / 'checks'
    try:
        if folder.resolve() != folder:
            return None
        for path in sorted(folder.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
                continue
            try:
                data = json.loads(path.read_text('utf-8-sig'))
            except (ValueError, RecursionError):
                continue
            if isinstance(data, dict) and isinstance(data.get('ok'), bool):
                return path, data
    except (OSError, RuntimeError):
        pass
    return None


def _issue(section, finding, build, scenes):
    name = str(finding.get('sourceFile') or '').replace(chr(92), '/')
    prefix = build.as_posix() + '/'
    if name.startswith(prefix):
        name = name[len(prefix):]
    if name.startswith('/') or ':' in name or '..' in name.split('/'):
        name = ''
    selector = str(finding.get('selector') or '')[:200]
    scene = next((s for s in scenes if name == f'compositions/{s}.html'), None)
    if not scene:
        scene = next((s for s in scenes if selector.split(' ')[0] == f'#{s}-composition'), None)
    code = str(finding.get('code') or 'check_failed')[:120]
    fix = finding.get('fixHint') or finding.get('fix')
    if code == 'font_family_without_font_face':
        fix = 'Use system-ui, sans-serif in CSS, inline styles and SVG, or declare a bundled local @font-face.'
    return CheckIssue(section=section, severity=finding['severity'], code=code,
                      message=str(finding.get('message') or code)[:400], file=name[:300] or None,
                      scene_id=scene, scene_ids=[scene] if scene else [], selector=selector or None,
                      fix=str(fix)[:300] if fix else None)


def _group_finding(groups, section, finding, build, scenes):
    issue = _issue(section, finding, build, scenes)
    # Preserve differences such as missing font names and animated properties.
    message = str(finding.get('message') or issue.code)
    if issue.selector and issue.code == 'gsap_non_transform_motion':
        message = message.replace(f'"{issue.selector}"', '"<target>"', 1)
    if issue.severity == 'warning':
        # One representative example per category. Full details stay in the CLI report.
        key = (issue.code,)
        issue.message = issue.message[:180]
        issue.selector = issue.selector if issue.selector and len(issue.selector) <= 80 else None
        issue.fix = None
    else:
        key = (section, issue.code, message, issue.fix, None if issue.scene_id else issue.file)
    if key not in groups:
        groups[key] = issue
        return
    group = groups[key]
    group.occurrences += 1
    if issue.scene_id and issue.scene_id not in group.scene_ids:
        group.scene_ids.append(issue.scene_id)


def collect_check(build, plans, current, source, *, failed):
    result = _read_check(build)
    report = CheckReport(errors=None, warnings=None, issues=[], report_path=None,
                         source_build_id=source.name if failed and source else None)
    if result is None:
        return report
    report_file, data = result
    if not failed:
        report.report_path = report_file.relative_to(plans.root).as_posix()
    scenes = [s['id'] for s in current['brief']['scenes']]
    counts = {'error': 0, 'warning': 0}
    groups = {'error': {}, 'warning': {}}
    for section, detail in data.items():
        if not isinstance(detail, dict):
            continue
        findings = detail.get('findings')
        if not isinstance(findings, list):
            findings = []
        for severity in counts:
            matches = [f for f in findings if isinstance(f, dict) and f.get('severity') == severity]
            count = detail.get(severity + 'Count')
            counts[severity] += max(len(matches), count if type(count) is int else 0)
            for f in matches:
                _group_finding(groups[severity], section, f, build, scenes)
    report.errors, report.warnings = counts.values()
    selected = groups['error'] if failed or report.errors else groups['warning']
    # File length alone has no effect on playback or legibility.
    selected.pop(('composition_file_too_large',), None)
    report.issues = list(selected.values())[:8]
    report.omitted_groups = len(selected) - len(report.issues)
    if failed:
        # The candidate is removed on failure. Save the full report outside that directory.
        path = plans.project_folder(current['plan_id']) / 'checks' / f'{build.name}.json'
        try:
            if path.resolve() == path:
                path.parent.mkdir(exist_ok=True)
                atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
                report.report_path = path.relative_to(plans.root).as_posix()
        except (OSError, RuntimeError):
            pass  # Keep the inline diagnostics even when the report cannot be persisted.
    return report


def check_failure(build, plans, current, source, exc, *, batch=False):
    report = collect_check(build, plans, current, source, failed=True)
    if report.errors:
        detail = next((i.message for i in report.issues if i.severity == 'error'), 'See the full report.')
        message = f'HyperFrames check failed ({report.errors} errors, {report.warnings} warnings). {detail}'
        if source:
            action = 'fix_source'
            hint = ('Batch discarded. Fix errors across scene_ids and resubmit ALL scene_updates with the same source_build_id.'
                    if batch else 'Fix blocking errors across scene_ids in the source build, then refresh with the same source_build_id.')
        else:
            action = 'fix_plan'
            hint = 'No build published. Correct the affected plan elements, sync, validate and prepare again.'
    else:
        action = 'inspect_check'
        message = str(exc).split('Report:')[0].strip() or 'HyperFrames check failed without a usable report.'
        hint = 'No confirmed blocking finding. Inspect available diagnostics. Do not guess from warnings or scan caches.'
    return Failure(ok=False, code='check_failed', error=message[:800], hint=hint,
                   diagnostics=report, next_actions=[action])
