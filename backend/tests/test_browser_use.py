from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.browser_use import (
    BrowserComponentManager,
    BrowserSessions,
    _validate_browser_url,
    create_browser_use_bundle,
)
from app.runtime import _browser_screenshot_policy
from langchain_core.messages import AIMessage


def test_browser_mode_is_scoped_and_preserves_old_session_on_failure(tmp_path, monkeypatch):
    import app.browser_use as browser_use

    class Session:
        fail = False

        def __init__(self, manager, mode=None):
            self.mode = mode or manager.default_mode
            self.closed = False

        def call(self, op, cancel_event):
            assert op == 'start'
            return {'ok': not self.fail}

        def close(self):
            self.closed = True

    monkeypatch.setattr(browser_use, '_BrowserSession', Session)
    manager = BrowserComponentManager(tmp_path)
    sessions = BrowserSessions(manager)
    try:
        original = sessions.get('a', create=True)
        other = sessions.get('b', create=True)
        manager.set_window_visible(False)
        assert sessions.get('c', create=True).mode == 'headless'
        assert original.mode == other.mode == 'headed'
        manager.set_window_visible(True)
        bundle = create_browser_use_bundle(run_id='r', session_id='a', sessions=sessions)
        tools = {item.name: item.tool for item in bundle.bindings}
        switch = tools['browser_set_mode']
        assert not switch.invoke({'mode': 'headed'})['changed']
        Session.fail = True
        assert not switch.invoke({'mode': 'headless'})['ok']
        assert sessions.get('a') is original and not original.closed
        Session.fail = False
        assert switch.invoke({'mode': 'headless'})['changed']
        assert original.closed and not other.closed
        status = tools['browser_component_status'].invoke({})
        assert status['active_mode'] == 'headless' and status['default_mode'] == 'headed'
        assert status['checked_mode'] == 'headless'
        assert tools['browser_component_status'].invoke({'mode': 'daily'})['checked_mode'] == 'daily'
        installed_modes = []

        def install(*, mode):
            installed_modes.append(mode)
            return {'ready': True, 'checked_mode': mode}

        monkeypatch.setattr(manager, 'install', install)
        assert tools['browser_setup'].invoke({})['ok']
        assert tools['browser_setup'].invoke({'mode': 'daily_background'})['ok']
        assert installed_modes == ['headless', 'daily_background']
        sessions.finish('a')
        assert sessions.get('a', create=True).mode == 'headed'
    finally:
        sessions.shutdown()


def test_daily_setup_skips_chromium_and_keeps_old_install_removable(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.browser_components import CORE, NODE
    previous = BrowserComponentManager(tmp_path)
    old_dir = tmp_path / 'playwright-core' / '1.62.0' / previous.target
    (old_dir / 'package').mkdir(parents=True)
    (old_dir / '.component').write_text('playwright-core@1.62.0')
    (old_dir / 'package' / 'cli.js').touch()
    manager = BrowserComponentManager(tmp_path)
    manager.set_browser_preferences(True, 'chrome', False)
    calls = []
    monkeypatch.setattr(manager, 'ensure', calls.append)
    monkeypatch.setattr(manager, '_core_ready', lambda: True)
    monkeypatch.setattr(manager, 'daily_executable', lambda channel: None)
    monkeypatch.setattr(manager, 'resolve', lambda key: SimpleNamespace(
        path=tmp_path, source='system', version='1') if key == NODE else None)
    assert not manager.install()['ready']
    assert calls == [NODE, CORE]
    state = manager.status(details=True)
    assert state['playwright-core']['version'] != '1.62.0'
    assert state['items'][-1]['retired']
    manager.remove('playwright-core@1.62.0')
    assert not old_dir.exists()


def test_daily_extension_worker_scope_and_disconnect(tmp_path, monkeypatch):
    import shutil
    import threading
    from app.browser_components import BrowserComponentManager

    node = shutil.which('node')
    if not node:
        pytest.skip('Requires Node')
    manager = BrowserComponentManager(tmp_path)
    manager.set_browser_preferences(True, 'chrome', True)
    fake = tmp_path / 'fixture.cjs'
    fake.write_text("""
    const {EventEmitter} = require('node:events');
    exports.chromium = {connectOverCDP:async (url, opts)=>{
      const h=opts.headers;
      if(url!=='extension://chrome' || !opts.noDefaults || h['x-playwright-extension-token'] ||
         h['x-playwright-extension-tab-group']!=='false' ||
         h['x-playwright-extension-close-tabs-on-disconnect']!=='false' ||
         h['x-playwright-extension-background']!=='true') throw Error();
      require('fs').appendFileSync(__filename+'.connections','1');
      const context=new EventEmitter();
      const tab=Object.assign(new EventEmitter(), {url:()=> 'https://8.8.8.8/test?private=1',
        setDefaultTimeout:()=>{}, close:async()=>{require('fs').writeFileSync(__filename+'.tab_closed','ok'); tab.emit('close')}, bringToFront:()=>{throw Error()},
        title:()=> 'Authorized', locator:()=>({count:()=>0,evaluateAll:()=>false,innerText:()=>'',ariaSnapshot:()=>''})});
      context.pages=()=>require('fs').existsSync(__filename+'.empty') ? [] : [tab];
      context.newPage=async ()=>{
        const newTab=Object.assign(new EventEmitter(), {url:tab.url, setDefaultTimeout:tab.setDefaultTimeout,
          goto:async()=>{}, title:tab.title, locator:tab.locator, close:async()=>{require('fs').appendFileSync(__filename+'.owned_closed','1'); newTab.emit('close')}});
        context.emit('page', newTab);
        return newTab;
      };
      return Object.assign(new EventEmitter(),{contexts:()=>[context],close:()=>require('fs').writeFileSync(__filename+'.closed','ok')});
    }};
    """, encoding='utf-8')
    monkeypatch.setattr(type(manager), 'node', property(lambda self: Path(node)))
    monkeypatch.setattr(manager, 'daily_executable', lambda channel: Path(node))
    monkeypatch.setattr(manager, '_core_ready', lambda: True)
    env = manager.env()
    monkeypatch.setattr(manager, 'env', lambda: {**env, 'HA_CORE': str(fake)})
    sessions = BrowserSessions(manager)
    try:
        bundle = create_browser_use_bundle(run_id='first', session_id='r', sessions=sessions)
        tools = {item.name: item.tool for item in bundle.bindings}
        listing = tools['browser_tabs'].invoke({})
        assert listing['ok'], listing
        assert listing['tabs'] == [{'id': 1, 'active': True, 'url': 'https://8.8.8.8/test'}]
        bundle.close()
        bundle = create_browser_use_bundle(run_id='second', session_id='r', sessions=sessions)
        tools = {item.name: item.tool for item in bundle.bindings}
        assert tools['browser_tabs'].invoke({}) == listing
        connections = Path(str(fake) + '.connections')
        assert connections.read_text() == '1'
        tools['browser_finish'].invoke({})
        assert not sessions.has('r')
        assert tools['browser_tabs'].invoke({}) == listing
        assert connections.read_text() == '11'
        assert tools['browser_switch_tab'].invoke({'tab_id': 1})['title'] == 'Authorized'
        assert not tools['browser_close_tab'].invoke({'tab_id': 1})['ok']
        assert not Path(str(fake)+'.tab_closed').exists()
        assert tools['browser_tabs'].invoke({}) == listing
        finish_result = tools['browser_finish'].invoke({'close_pages': True})
        assert finish_result['ok'] and finish_result['closed_tabs'] == 0 and finish_result['failed_tabs'] == 0
        assert not Path(str(fake)+'.tab_closed').exists()
        assert Path(str(fake)+'.closed').is_file()
        tools['browser_tabs'].invoke({})
        assert not tools['browser_set_mode'].invoke({'mode': 'daily'})['ok']
        assert sessions.get('r').mode == manager.default_mode == 'daily_background'
        manager.set_browser_preferences(False, 'chrome', True)
        assert tools['browser_set_mode'].invoke({'mode': 'daily_background'})['changed'] is False
        assert manager.default_mode == 'headed'
        tools['browser_finish'].invoke({})
        assert Path(str(fake)+'.closed').is_file()
        manager.set_browser_preferences(True, 'chrome', True)

        def cancel_on_reply(session, is_first_connection):
            cancelled = threading.Event()
            get_response = session.responses.get

            def get_and_cancel(*args, **kwargs):
                reply = get_response(*args, **kwargs)
                cancelled.set()
                return reply

            with monkeypatch.context() as patch:
                patch.setattr(session.responses, 'get', get_and_cancel)
                assert session.call('tabs', cancelled) == {'ok': False, 'error': 'Cancelled'}
            assert session.closed is is_first_connection

        cancel_on_reply(sessions.get('r', create=True), True)
        assert not sessions.has('r')
        assert connections.read_text() == '1111'
        Path(str(fake)+'.empty').touch()
        assert tools['browser_tabs'].invoke({}) == {'ok': True, 'tabs': []}
        attached = sessions.get('r')
        cancel_on_reply(attached, False)
        assert sessions.get('r') is attached
        assert tools['browser_open'].invoke({'url': 'https://8.8.8.8/test'})['ok']
        opened_tabs = tools['browser_tabs'].invoke({})['tabs']
        assert len(opened_tabs) == 1
        assert tools['browser_close_tab'].invoke({'tab_id': opened_tabs[0]['id']}) == {'ok': True, 'tabs': []}
        assert sessions.get('r') is attached
        assert tools['browser_open'].invoke({'url': 'https://8.8.8.8/test'})['ok']
        assert len(tools['browser_tabs'].invoke({})['tabs']) == 1
        finish_result = tools['browser_finish'].invoke({'close_pages': True})
        assert finish_result['ok'] and finish_result['closed_tabs'] == 1 and finish_result['failed_tabs'] == 0
        assert Path(str(fake)+'.owned_closed').read_text() == '11'
        assert not Path(str(fake)+'.tab_closed').exists()
        assert not sessions.has('r')
        assert connections.read_text() == '11111'
    finally:
        sessions.shutdown()


def test_browser_component_manager_uses_user_component_root(tmp_path: Path) -> None:
    root = tmp_path / "components"
    manager = BrowserComponentManager(root)

    status = manager.status(details=True)

    assert status["node"]["version"] == "24.14.1"
    assert all(item["path"].startswith(str(root.resolve())) for item in status["items"])
    assert status["ready"] is False
    assert status["node"]["installed"] is False
    assert status["browser"] is None or Path(status["browser"]).is_file()
    assert status["playwright-core"]["installed"] is False
    assert status["chromium"]["installed"] is False


def test_browser_component_manager_refuses_removal_while_run_is_active(tmp_path: Path) -> None:
    manager = BrowserComponentManager(tmp_path / "components")
    manager.register("test", __import__("app.components", fromlist=["Component"]).Component("test", "1", "entry", lambda stage: (stage / "entry").write_text("ready")))
    key = "test@1"
    manager.active[key] += 1

    with pytest.raises(RuntimeError):
        manager.remove(key)

    manager.active[key] -= 1
    manager.ensure(key)
    assert manager.remove(key) is None
    assert manager.installed(key) is False


def test_component_manager_refuses_dependency_removal_and_reuses_versions(tmp_path: Path) -> None:
    from app.components import Component

    manager = BrowserComponentManager(tmp_path / "components")
    manager.register("other-tool", Component("other-runtime", "7", "runtime", lambda stage: (stage / "runtime").write_text("ok")))
    manager.register("other-tool", Component("dependent", "2", "tool", lambda stage: (stage / "tool").write_text("ok"), ("other-runtime@7",)))
    manager.ensure("dependent@2")
    shared = manager.describe("other-runtime@7")
    assert shared["required_by"] == ["dependent@2"]
    assert shared["consumers"] == ["other-tool"]
    with pytest.raises(RuntimeError, match="required"):
        manager.remove("other-runtime@7")
    manager.remove("dependent@2")
    manager.remove("other-runtime@7")


def test_component_manager_does_not_remove_unowned_files(tmp_path: Path) -> None:
    from app.components import Component

    manager = BrowserComponentManager(tmp_path / "components")
    manager.register("test", Component("test", "1", "entry", lambda stage: (stage / "entry").write_text("ok")))
    path = manager.path("test@1")
    path.mkdir(parents=True)
    (path / "entry").write_text("user data")
    with pytest.raises(ValueError, match="unmanaged"):
        manager.remove("test@1")
    assert (path / "entry").read_text() == "user data"


def test_component_manager_reuses_external_dependency_without_installing(tmp_path: Path) -> None:
    from app.components import Component, ComponentLocation, ComponentManager

    executable = tmp_path / "system-node"
    executable.write_text("external runtime")
    manager = ComponentManager(tmp_path / "managed")
    manager.register("browser", Component(
        "node", "24.14.1", "node.exe", lambda stage: pytest.fail("managed install should be skipped"),
        detect_external=lambda: ComponentLocation(executable, "v24.15.0", "system"),
    ))

    manager.ensure("node@24.14.1")

    details = manager.describe("node@24.14.1")
    assert details["installed"] is False
    assert details["available"] is True
    assert details["source"] == "system"
    assert details["resolved_version"] == "v24.15.0"
    assert details["resolved_path"] == str(executable)
    assert not manager.path("node@24.14.1").exists()


def test_browser_manager_accepts_only_supported_lts_system_node(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    import app.browser_components as browser_components
    from app.browser_components import NODE

    manager = BrowserComponentManager(tmp_path / "components")
    executable = tmp_path / "node"
    executable.write_text("node")
    monkeypatch.setattr(browser_components.shutil, "which", lambda name: str(executable))
    monkeypatch.setattr(browser_components.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="v22.15.0\n"))
    assert manager.resolve(NODE).version == "v22.15.0"
    monkeypatch.setattr(browser_components.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="v20.19.0\n"))
    executable.write_text("updated node")
    assert manager.resolve(NODE) is None


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/Users/example/private.txt",
        "http://localhost/admin",
        "http://127.0.0.1/",
        "http://192.168.1.1/",
        "http://[2001:2::1]/",
        "http://[2001:db8::1]/",
        "http://user:pass@example.com/",
    ],
)
def test_browser_navigation_rejects_non_public_targets(url: str) -> None:
    with pytest.raises(ValueError):
        _validate_browser_url(url)


def test_browser_navigation_accepts_public_http_scheme_without_network_lookup() -> None:
    assert _validate_browser_url("https://8.8.8.8/example") == "https://8.8.8.8/example"


def test_browser_bundle_is_explicit_and_setup_requires_approval(tmp_path: Path) -> None:
    bundle = create_browser_use_bundle(run_id="run-1", component_root=tmp_path / "components")
    tools = {binding.name: binding for binding in bundle.bindings}

    assert set(tools) == {
        "browser_set_mode",
        "browser_component_status",
        "browser_setup",
        "browser_open",
        "browser_inspect",
        "browser_click",
        "browser_fill",
        "browser_press",
        "browser_screenshot",
        "browser_finish",
        "browser_tabs", "browser_switch_tab", "browser_close_tab",
    }
    assert tools["browser_setup"].requires_approval is True
    assert tools["browser_open"].requires_approval is False
    assert tools["browser_click"].requires_approval is True
    assert tools["browser_screenshot"].requires_approval is False
    assert tools["browser_finish"].requires_approval is False
    assert tools["browser_finish"].tool.invoke({})["ok"] is True
    assert tools["browser_component_status"].tool.invoke({})["ready"] is False
    assert tools["browser_open"].tool.invoke({"url": "http://127.0.0.1/"})["ok"] is False
    bundle.close()


@pytest.mark.parametrize("vision", [False, True])
def test_browser_approvals_follow_controlled_and_full_access_policy(tmp_path: Path, vision: bool) -> None:
    from app.runtime import _browser_interrupts, _effective_tool_approval_names, _external_tool_interrupts
    from app.models import PermissionPolicy

    bundle = create_browser_use_bundle(run_id="test", component_root=tmp_path, vision=vision)
    controlled = {"browser_setup", "browser_set_mode", "browser_click", "browser_fill", "browser_press"}
    if vision:
        controlled.add("browser_send_screenshot")
    base_chat = _browser_interrupts(bundle)
    external = _external_tool_interrupts(PermissionPolicy(), bundle)
    assert set(base_chat) == controlled
    assert set(external) == controlled
    press = base_chat["browser_press"]
    assert press["allowed_decisions"] == ["approve"]
    assert press["when"](SimpleNamespace(tool_call={"args": {"key": "Enter"}})) is True
    assert press["when"](SimpleNamespace(tool_call={"args": {"key": "Tab"}})) is False
    assert external["browser_press"]["when"] is press["when"]
    assert _effective_tool_approval_names(
        PermissionPolicy(), bundle, frozenset(), full_access_resume=False,
    ) == frozenset(controlled)
    for permissions in (
        {"execution_backend": "local_shell", "execute": "allow"},
        {"execution_backend": "filesystem", "execute": "deny", "task": "allow", "run_agent_script": "allow"},
    ):
        policy = PermissionPolicy.model_validate({
            "filesystem_read": "allow", "filesystem_write": "allow", **permissions,
        })
        assert _external_tool_interrupts(policy, bundle) == {}
        for resume in (False, True):
            assert _effective_tool_approval_names(policy, bundle, frozenset(), full_access_resume=resume) == frozenset()
    assert "explicit confirmation" in " ".join(bundle.system_prompt_instructions)
    bundle.close()


def test_browser_screenshot_is_held_until_explicit_send_and_added_once(tmp_path: Path, monkeypatch) -> None:
    import app.browser_use as browser_use
    from langchain_core.messages import HumanMessage

    manager = BrowserComponentManager(tmp_path / "components")

    import io
    import queue
    import threading
    from types import SimpleNamespace

    def fake_init(self, manager):
        self.mode = manager.default_mode
        self.lock = threading.RLock()
        self.closed = False
        self.capture = self.capture_id = None
        self.responses = queue.Queue()
        self.process = SimpleNamespace(stdin=io.StringIO(), wait=lambda **kw: 0)
        self.manager, self.keys = manager, []
        self.responses.put('{"ok":true}')
        for _ in range(4):
            self.responses.put('{"ok":true,"image":"ZmFrZS1pbWFnZQ=="}')

    monkeypatch.setattr(browser_use._BrowserSession, "__init__", fake_init)
    sessions = BrowserSessions(manager)
    first = create_browser_use_bundle(
        run_id="first-run", session_id="conversation-1", sessions=sessions, project_root=tmp_path,
    )
    tools = {item.name: item.tool for item in first.bindings}
    assert tools["browser_open"].invoke({"url": "https://8.8.8.8"})["ok"] is True
    capture = tools["browser_screenshot"].invoke({})
    assert capture["sent"] is False
    assert "image_base64" not in capture
    saved_path = Path(capture["saved_path"])
    assert saved_path.is_relative_to(tmp_path / "output" / "playwright" / "browser-use" / "first-run")
    assert saved_path.read_bytes() == b"fake-image"
    first.close()
    assert sessions.has("conversation-1") is True
    assert sessions.has("first-run") is False

    delivery = browser_use.ScreenshotDelivery('second-run')
    second = create_browser_use_bundle(screenshot_delivery=delivery,
        run_id="second-run", session_id="conversation-1", sessions=sessions, vision=True,
        project_root=tmp_path,
    )
    send = {item.name: item.tool for item in second.bindings}["browser_send_screenshot"]
    result = send.invoke({"capture_id": capture["capture_id"], "reason": "DOM did not expose a chart"})
    assert result["queued_for_next_visual_request"] is True
    request = {}

    class Middleware:
        pass

    original = [AIMessage(content="follow up")]

    def browser_image():
        request["called"] = request.get("called", 0) + 1
        return delivery.take()

    wrapped = _browser_screenshot_policy(Middleware, browser_image)
    model_request = type("ModelRequest", (), {
        "messages": original,
        "override": lambda self, **kw: type("Override", (), kw)(),
    })()
    forwarded = wrapped.wrap_model_call(model_request, lambda value: value)
    assert len(original) == 1
    assert len(forwarded.messages) == 2
    assert isinstance(forwarded.messages[-1], HumanMessage)
    assert "ZmFrZS1pbWFnZQ==" in str(forwarded.messages[-1].content)
    assert delivery.take() is None
    session = sessions.get('conversation-1')
    timestamp = session.last_used_at
    assert sessions.has('conversation-1') and session.last_used_at == timestamp
    screenshot = {item.name: item.tool for item in second.bindings}['browser_screenshot']
    another = screenshot.invoke({})
    assert Path(another['saved_path']).parent.name == 'second-run'
    assert send.invoke({'capture_id': another['capture_id'], 'reason': 'chart'})['ok']
    third = browser_use.ScreenshotDelivery('third-run')
    assert third.take() is None
    second.close()
    assert delivery.take() is None
    assert not delivery.queue('second-run', 'late')
    assert not third.queue('second-run', 'wrong run')
    monkeypatch.setattr(browser_use, '_persist_screenshot', lambda *args: (_ for _ in ()).throw(OSError('disk full')))
    failure = tools['browser_screenshot'].invoke({})
    assert 'disk full' in failure['error'] and not session.closed
    assert tools["browser_finish"].invoke({})["ok"] is True
    assert sessions.has("conversation-1") is False
    second.close()
    sessions.shutdown()


def test_browser_screenshot_masks_sensitive_fields_only() -> None:
    import base64
    import io
    import os
    import shutil
    import subprocess

    from PIL import Image
    from app.browser_components import system_browsers
    from app.browser_use import _WORKER_JS

    core = Path(__file__).resolve().parents[2] / 'frontend/node_modules/playwright-core'
    exe = next((path for path in system_browsers() if path.is_file()), None)
    node = shutil.which('node')
    if not (node and exe and core.is_dir()):
        pytest.skip('Requires Node, frontend Playwright Core and local Chrome or Edge')

    # Exercise the worker against an offline fixture with one solid green field per row.
    script = _WORKER_JS.split('const rl = readline.createInterface')[0] + r'''
    (async () => {
      browser = await chromium.launch({executablePath:process.env.HA_EXE, chromiumSandbox:true});
      page = await (await browser.newContext()).newPage();
      await page.route('https://fixture.invalid/', route => route.fulfill({
        contentType:'text/html; charset=utf-8', body: `<style>
        body {margin:0} body > * {display:block; background:lime; border:0; padding:0;
          width:240px; height:48px; box-sizing:border-box}
        </style><input type="search" value="query"><input><textarea></textarea>
        <div contenteditable></div><input type="password"><input placeholder="验证码">
        <input autocomplete="section-pay billing cc-number"><input autocomplete="one-time-code">
        <input name="cvv" value="hidden123"><iframe></iframe><button>Visible</button>`
      }));
      await page.goto('https://fixture.invalid/');
      const snapshot = await run({op:'inspect'});
      if (!snapshot.accessibility.includes('Visible') || JSON.stringify(snapshot).includes('hidden123')) throw Error('redaction');
      registerTab(page);
      page.context().on('page', registerTab);
      const popup = await page.context().newPage();
      await popup.route('https://fixture.invalid/tab', route=>route.fulfill({contentType:'text/html',body:'<p>New tab</p>'}));
      await popup.goto('https://fixture.invalid/tab');
      if ((await run({op:'tabs'})).tabs.length!==2) throw Error('list');
      if ((await run({op:'switch_tab',tab_id:2})).text!=='New tab') throw Error('switch');
      if ((await run({op:'close_tab',tab_id:2})).tabs.length!==1) throw Error('close');
      process.stdout.write((await run({op:'screenshot'})).image);
    })().finally(async () => { await browser?.close(); });
    '''
    data = subprocess.check_output(
        [node, '-e', script], env={**os.environ, 'HA_CORE': str(core), 'HA_EXE': str(exe)}, timeout=30,
    )
    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        for row in range(10):
            pixel = image.getpixel((160, row * 48 + 24))
            expected = (0, 255, 0) if row < 4 else (229, 231, 235)
            assert pixel == pytest.approx(expected, abs=6), row


def test_select_saved_screenshots_across_close_and_restart(tmp_path, monkeypatch):
    import io
    import queue
    import threading
    from types import SimpleNamespace
    from app.browser_use import ScreenshotDelivery, _BrowserSession
    from app.store import Store

    store = Store(tmp_path / 'state.sqlite3')
    project = store.open_project(str(tmp_path))
    chat = store.create_conversation(project.id).id
    other = store.create_conversation(project.id).id
    manager = BrowserComponentManager(tmp_path / 'components')
    monkeypatch.setattr(manager, 'status', lambda **kwargs: {'ready': False})
    sessions = BrowserSessions(manager, store=store)
    session = _BrowserSession.__new__(_BrowserSession)
    session.manager, session.keys, session.mode = manager, [], 'headed'
    session.lock, session.closed = threading.RLock(), False
    session.process = SimpleNamespace(stdin=io.StringIO(), wait=lambda **kw: 0)
    session.responses = queue.Queue()
    session.responses.put('{"ok":true,"image":"b2xk"}')
    session.responses.put('{"ok":true,"image":"bmV3"}')
    sessions.sessions[chat] = session

    def tools_for(conversation, run_id):
        delivery = ScreenshotDelivery(run_id)
        bundle = create_browser_use_bundle(run_id=run_id, session_id=conversation, sessions=sessions,
            project=project, vision=True, screenshot_delivery=delivery)
        return {b.name: b.tool for b in bundle.bindings}, delivery

    tools, delivery = tools_for(chat, 'first')
    first, last = [tools['browser_screenshot'].invoke({}) for _ in range(2)]
    request = {'capture_id': first['capture_id'], 'reason': 'chart'}
    assert tools['browser_send_screenshot'].invoke(request)['source'] == 'file'
    assert delivery.take() == 'b2xk'
    assert tools['browser_send_screenshot'].invoke(dict(request, capture_id=last['capture_id']))['source'] == 'memory'
    assert delivery.take() == 'bmV3'
    tools['browser_finish'].invoke({})
    sessions.shutdown()
    store.close()
    store = Store(tmp_path / 'state.sqlite3')
    sessions = BrowserSessions(manager, store=store)
    tools, delivery = tools_for(chat, 'resumed')
    listing = tools['browser_component_status'].invoke({'screenshot_offset': 0})['screenshots']
    assert [row['capture_id'] for row in listing] == [last['capture_id'], first['capture_id']]
    assert tools['browser_send_screenshot'].invoke(request)['source'] == 'file'
    assert delivery.take() == 'b2xk' and not sessions.has(chat)
    foreign, denied = tools_for(other, 'other')
    assert foreign['browser_component_status'].invoke({'screenshot_offset': 0})['screenshots'] == []
    assert not foreign['browser_send_screenshot'].invoke(request)['ok'] and denied.take() is None
    path = Path(first['saved_path'])
    path.write_bytes(b'new')
    assert not tools['browser_send_screenshot'].invoke(request)['ok']
    path.unlink()
    assert not tools['browser_send_screenshot'].invoke(request)['ok'] and delivery.take() is None
    store.delete_conversation(chat)
    assert not store.browser_screenshot_history(chat, 0) and Path(last['saved_path']).exists()
    store.close()


def test_browser_screenshot_persistence_is_optional_without_project_root(tmp_path: Path) -> None:
    import base64
    import app.browser_use as browser_use

    assert browser_use._persist_screenshot(base64.b64encode(b"jpeg-data").decode(), None, "capture") is None
    assert list(tmp_path.iterdir()) == []


def test_browser_session_expires_after_conversation_idle_timeout(tmp_path: Path, monkeypatch) -> None:
    import time
    import app.browser_use as browser_use

    manager = BrowserComponentManager(tmp_path / "components")

    class FakeSession:
        mode = 'headed'

        def __init__(self, component_manager, screenshot_dir=None):
            self.manager = component_manager
            self.screenshot_dir = screenshot_dir
            self.closed = False
            self.last_used_at = time.monotonic()

        def close(self):
            self.closed = True

    monkeypatch.setattr(browser_use, "_BrowserSession", FakeSession)
    sessions = BrowserSessions(manager, idle_timeout_seconds=0.02, reap_interval_seconds=0.005)
    daily = sessions.get('daily-chat', create=True)
    daily.mode = 'daily'
    session = sessions.get("conversation-id", create=True)
    deadline = time.monotonic() + 1
    while not session.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert session.closed is True
    assert sessions.has("conversation-id") is False
    assert sessions.get('daily-chat') is daily and not daily.closed
    sessions.shutdown()
    assert daily.closed


@pytest.mark.parametrize('outcome', ['cancel', 'close', 'different-model', 'success', 'failure'])
def test_approved_capture_cannot_escape_execution_or_model(outcome):
    import threading
    from types import SimpleNamespace
    from app.browser_use import ScreenshotDelivery

    cancelled = threading.Event()
    delivery = ScreenshotDelivery('run-b', cancelled)
    target = object()
    policy = _browser_screenshot_policy(object, delivery.take, target_model=target)
    request = SimpleNamespace(model=target, messages=[], override=lambda **kw: SimpleNamespace(**kw))
    assert delivery.queue('run-b', 'image-b')
    assert not delivery.queue('run-b', 'replacement')
    if outcome == 'cancel':
        cancelled.set()
    elif outcome == 'close':
        delivery.close()
    elif outcome == 'different-model':
        request.model = object()
    if outcome == 'failure':
        def fail(_):
            raise RuntimeError('provider failed')
        with pytest.raises(RuntimeError):
            policy.wrap_model_call(request, fail)
    else:
        sent = policy.wrap_model_call(request, lambda req: req.messages)
        assert ('image-b' in str(sent)) == (outcome == 'success')
    request.model = target
    assert policy.wrap_model_call(request, lambda req: req.messages) == []
    assert ScreenshotDelivery('run-c').take() is None


def test_installed_parent_repairs_missing_external_dependency(tmp_path):
    from app.components import Component, ComponentLocation, ComponentManager
    external = tmp_path / 'node'
    external.write_text('system')
    manager = ComponentManager(tmp_path / 'managed')
    manager.register('browser', Component('node', '1', 'node', lambda path: (path / 'node').touch(),
                     detect_external=lambda: ComponentLocation(external, '1', 'system')),
                     Component('core', '1', 'cli', lambda path: (path / 'cli').touch(), ('node@1',)))
    manager.ensure('core@1')
    assert not manager.installed('node@1')
    external.unlink()
    manager.ensure('core@1')
    assert manager.installed('node@1')
    (manager.path('core@1') / 'cli').unlink()
    manager.remove('core@1')
    assert not manager.owned('core@1')


def test_browser_checks_cache_probes_and_retry_on_install(tmp_path, monkeypatch):
    import app.browser_components as bc
    from types import SimpleNamespace
    from app.components import ComponentLocation
    manager = BrowserComponentManager(tmp_path / 'managed')
    node, core, edge, chrome = [tmp_path / name for name in ('node','cli.js','edge','chrome')]
    for path in (node, core, edge, chrome, tmp_path / 'index.js'):
        path.touch()
    real_resolve = manager.resolve
    monkeypatch.setattr(manager, 'resolve', lambda k: ComponentLocation(node if k == bc.NODE else core, '1', 'system')
                        if k in (bc.NODE, bc.CORE) else real_resolve(k))
    monkeypatch.setattr(bc, 'system_browsers', lambda: iter([edge, chrome]))
    monkeypatch.setattr(bc.subprocess, 'run', lambda *args, **kw: SimpleNamespace(stdout='Version '+bc.PLAYWRIGHT_VERSION))
    attempts = []
    def probe(path):
        attempts.append(path)
        if path == edge:
            raise OSError('unusable')
    monkeypatch.setattr(manager, 'probe', probe)
    assert manager.status()['browser'] == 'chrome'
    assert manager.status(details=True)['ready']
    assert attempts == [edge, chrome]
    assert manager.install()['ready']
    assert attempts == [edge, chrome, edge, chrome]


@pytest.mark.parametrize('decision', ['approve', 'reject'])
@pytest.mark.parametrize('closed', [True, False])
def test_screenshot_approval_resume_and_checkpoint(tmp_path, decision, closed):
    import threading
    from langchain.agents import create_agent
    from langchain.agents.middleware import HumanInTheLoopMiddleware
    from langchain.agents.middleware.types import AgentMiddleware
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from app.browser_use import ScreenshotDelivery, _BrowserSession

    received = []
    class Recorder(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            received.append(str(messages))
            return super()._generate(messages, *args, **kwargs)

    sessions = BrowserSessions(BrowserComponentManager(tmp_path))
    session = _BrowserSession.__new__(_BrowserSession)
    session.lock = threading.RLock()
    session.closed = False
    session.capture_id = '1234567890abcdef'
    session.capture = 'ZmFrZS1pbWFnZQ=='
    chat = 'chat'
    if closed:
        import hashlib
        from app.store import Store
        from app.browser_use import _persist_screenshot
        sessions.store = Store(tmp_path / 'state.sqlite3')
        chat = sessions.store.create_conversation(sessions.store.open_project(str(tmp_path)).id).id
        path = _persist_screenshot(session.capture, tmp_path / 'output/playwright/browser-use/a', session.capture_id)
        sessions.store.register_browser_screenshot(chat, session.capture_id, path, hashlib.sha256(b'fake-image').hexdigest())
    else:
        sessions.sessions[chat] = session
    checkpoint = InMemorySaver()
    config = {'configurable': {'thread_id': 'chat'}}
    def invoke(run_id, message, response):
        delivery = ScreenshotDelivery(run_id)
        bundle = create_browser_use_bundle(run_id=run_id, session_id=chat, sessions=sessions, project_root=tmp_path,
                                           vision=True, screenshot_delivery=delivery)
        model = Recorder(responses=[response])
        agent = create_agent(model, tools=bundle.tools, checkpointer=checkpoint, middleware=[
            _browser_screenshot_policy(AgentMiddleware, delivery.take, target_model=model),
            HumanInTheLoopMiddleware(interrupt_on={'browser_send_screenshot': True}),
        ])
        try:
            return agent.invoke(message, config)
        finally:
            bundle.close()

    first = invoke('b', {'messages': [('user','inspect chart')]}, AIMessage(content='', tool_calls=[{
        'name':'browser_send_screenshot', 'args':{'capture_id':session.capture_id,'reason':'chart'}, 'id':'send',
    }]))
    assert first['__interrupt__']
    resumed = invoke('b', Command(resume={'decisions':[{'type':decision}]}), AIMessage(content='done'))
    invoke('c', {'messages':[('user','next question')]}, AIMessage(content='ok'))
    assert ['data:image/jpeg' in entry for entry in received] == [False, decision == 'approve', False]
    assert 'data:image/jpeg' not in str(resumed)
    assert all('data:image/jpeg' not in str(item.checkpoint) for item in checkpoint.list(config))
    if closed:
        sessions.store.close()



def test_system_core_requires_matching_global_package(tmp_path, monkeypatch):
    import json
    import os
    import app.browser_components as bc
    manager = BrowserComponentManager(tmp_path / 'managed')
    monkeypatch.setenv('APPDATA', str(tmp_path))
    monkeypatch.setattr(bc.shutil, 'which', lambda _: str(tmp_path / 'bin/node'))
    package = tmp_path / ('npm' if os.name == 'nt' else 'lib') / 'node_modules/playwright-core'
    package.mkdir(parents=True)
    (package / 'index.js').touch()
    (package / 'cli.js').touch()
    for version in ('0.0.1', bc.PLAYWRIGHT_VERSION):
        (package / 'package.json').write_text(json.dumps({'name': 'playwright-core', 'version': version}))
        if version != bc.PLAYWRIGHT_VERSION:
            assert manager.resolve(bc.CORE) is None
        else:
            assert manager.resolve(bc.CORE).source == 'system'
            assert Path(manager.env()['HA_CORE']) == package
