"""720p PC combat session. Import only inside the isolated client or offline replay."""

import json
import os
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

from . import FrameUnavailable
from .bundle_info import VERSION, installation_root
from .config import DEFAULT_ATTACH

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = installation_root(ROOT) / VERSION
LOGS = ROOT / "logs" / "combat_720p"
HOLDER = "__RealTimeTaskAction_Holder"
ENTRY = "AutoFightEntryRecognition"
ACTION = "AutoFightMainAction"
SLEEP = "RealTimeSleep"
SPACE = "InProtocolSpace"
TOUCH = "ProtocolSpaceTouchStartTouch"  # InProtocolSpace AND ProtocolSpaceTouchStartPrompt
STARTED = "ProtocolSpaceFightStartSuccess"
# The restart image is shared, but its search region differs by stage.
STAGE_NODES = {
    "": (STARTED, TOUCH),
    "_war_echo": ("WarEchoFightStart", "WarEchoTouchStart"),
    "_umbral": ("UmbralMonumentFightStart", "UmbralMonumentTouchStart"),
}
# The SDK owns max_hit and JumpBack for a whole approach, including the original target detector.
# Entry, optional mechanism popup, forward, target, lost. Each new attempt clears its own counters.
APPROACHES = {
    "approach": (
        "ProtocolSpaceEnterSpaceSuccess", "ProtocolSpaceMechanismPopupClose", "ProtocolSpaceEnterSpaceMove",
        "ProtocolSpaceTouchStartMoveToTarget", "ProtocolSpaceTouchStartNotFound",
    ),
    "approach_war_echo": (
        "WarEchoStageStart", "WarEchoMechanismPopupClose", "WarEchoTouchMove",
        "WarEchoTouchMoveToTarget", "WarEchoTouchNotFound",
    ),
    "approach_umbral": (
        "UmbralMonumentStageStart", None, "UmbralMonumentTouchMove",
        "UmbralMonumentTouchMoveToTarget", "UmbralMonumentTouchNotFound",
    ),
}
OBSERVATIONS = {
    phase + suffix: {started: "started", touch: "touch"}
    for suffix, (started, touch) in STAGE_NODES.items()
    for phase in ("challenge", "confirm")
}
OBSERVATIONS["space"] = {SPACE: "space"}
TRIAL_START = "TrialOfSwordmancyStartTrial"
TRIAL_TEAM = "TrialOfSwordmancyPrepareTeam"
TRIAL_CONFIRM = "TrialOfSwordmancyConfirmTeam"
EXIT_TOUCH = "ProtocolSpaceTouchExitTouch"
EXIT_FAILED = "ProtocolSpaceOperationFailed"
EXIT_MOVE = "ProtocolSpaceTouchExitMoveToTarget"
EXIT_LOST = "ProtocolSpaceTouchExitNotFound"
REWARD_PAGE = "ProtocolSpaceReward"
REWARD_CONFIRM = "ProtocolSpaceRewardConfirmDialog"
TRIAL_FINISH = "TrialOfSwordmancyFightFinish"
TRIAL_WIN = "TrialOfSwordmancyFightSuccess"
TRIAL_LOSS = "TrialOfSwordmancyFightFail"
TRIAL_TARGET = "TrialOfSwordmancyChallengeTarget"
TRIAL_BACKGROUND = "TrialOfSwordmancyChallengeBackground"
TRIAL_CLOSE = "TrialOfSwordmancyCloseChallengeTarget"
SIZE = (1280, 720)


def _observe_only():
    return {"action": "DoNothing", "next": [], "on_error": [], "pre_delay": 0, "post_delay": 0}


def _approach(operation):
    entry, popup, move, target, lost = APPROACHES[operation]
    started, touch = STAGE_NODES[operation.removeprefix("approach")]
    # Keep the original stage's ClearHitCount, max_hit, objective OCR and movement delays.
    # A resumed task can already be at the prompt or fighting. Never step past either state.
    stop = [started, "AutoFight"]
    first = [started, touch, "AutoFight", move]
    if popup:
        first.insert(0, ("[JumpBack]" if operation == "approach_war_echo" else "") + popup)
    overrides = {
        entry: {"next": first, "on_error": []},
        move: {"next": [started, touch, "AutoFight", move, "[JumpBack]" + target, "[JumpBack]" + lost]},
        started: _observe_only(),
        "AutoFight": _observe_only(),
    }
    if operation == "approach":
        # Preserve the in-space transition after touch. Cut off the original reward/retreat tree.
        overrides["ProtocolSpaceFightStartWait"] = {"next": stop}
        overrides[popup] = {"next": [started, touch, "AutoFight", move]}
    else:
        overrides[touch] = {"next": stop}
    return entry, overrides, {started: "started", "AutoFight": "combat"}


def _prepare_trial():
    # Re-enter at the team screen or an already loaded trial if a pause interrupted confirmation.
    results = {node: "prepared" for node in (TRIAL_CONFIRM, TRIAL_BACKGROUND, TRIAL_FINISH, "AutoFight")}
    overrides = {
        HOLDER: {"next": [TRIAL_TEAM, TRIAL_START, TRIAL_BACKGROUND, TRIAL_FINISH, "AutoFight"]},
        TRIAL_CONFIRM: {"next": [], "on_error": []},
        TRIAL_BACKGROUND: _observe_only(), TRIAL_FINISH: _observe_only(), "AutoFight": _observe_only(),
    }
    return overrides, results


def _space_fight(attach):
    # Stop before spending sanity or retrying a failed round. The host owns both decisions.
    results = {REWARD_PAGE: "reward", REWARD_CONFIRM: "reward_confirm", EXIT_FAILED: "failed"}
    # Keep FocusOCRAction, including its original freeze wait, but never enter the claim tree.
    overrides = {node: {"next": [], "on_error": []} for node in (REWARD_PAGE, REWARD_CONFIRM)}
    overrides[EXIT_FAILED] = _observe_only()
    # The generic confirm/cancel pair is evidence only AFTER the original exit prompt triggered F.
    # The distinctive reward icon can also be present when resuming a paused task.
    overrides[HOLDER] = {"next": [
        REWARD_PAGE, EXIT_TOUCH, EXIT_FAILED, "[JumpBack]AutoFight",
        "[JumpBack]" + EXIT_MOVE, "[JumpBack]" + EXIT_LOST,
    ]}
    overrides["AutoFight"] = {"attach": attach}
    return overrides, results


def load_bindings():
    """Load the component's private bindings in the isolated worker process."""
    if not (BUNDLE / "bindings/maa/__init__.py").is_file():
        raise RuntimeError("请先运行 scripts/setup_combat_720p.py 安装 720P 战斗组件")
    LOGS.mkdir(parents=True, exist_ok=True)
    os.environ["MAAFW_BINARY_PATH"] = str(BUNDLE / "maafw")
    sys.path.insert(0, str(BUNDLE / "bindings"))
    from maa.define import LoggingLevelEnum
    from maa.tasker import Tasker

    Tasker.set_log_dir(LOGS)
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_save_on_error(False)


def win32_controller(hwnd):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

    seize = MaaWin32InputMethodEnum.Seize
    return Win32Controller(hwnd, MaaWin32ScreencapMethodEnum.ScreenDC, seize, seize)


class Session:
    """A worker owns exactly one engine, one controller and one persistent analyzer."""

    def __init__(self, controller, guard, language, *, engine="python"):
        if engine not in {"reference", "python"}:
            raise ValueError("未知的 720P 战斗引擎")
        from maa.resource import Resource
        from maa.tasker import Tasker

        self.controller = controller
        self.guard = guard
        self.language = language
        self.agent = None
        self.engine = engine
        self.client = None
        self.callbacks = None
        self.resource = Resource()
        self.tasker = Tasker()
        self.bound = False

    def start(self):
        interface = json.loads((BUNDLE / "interface.json").read_text(encoding="utf-8-sig"))
        if interface["version"] != BUNDLE.name:
            raise RuntimeError("720P 资源版本不匹配")
        front = next(item for item in interface["controller"] if item["name"] == "Win32-Front")
        model = BUNDLE / "resource/model"
        for name, size in (
            ("detect/AutoFight/autofightv13.onnx", 37960805),
            ("detect/ProtocolSpace/best.onnx", 10604890),
            ("ocr/det.onnx", 9893172),
            ("ocr/rec.onnx", 21146753),
            ("ocr/keys.txt", 93655),
        ):
            if (model / name).stat().st_size != size:
                raise RuntimeError(f"720P 模型不完整 {name}")
        self.guard()
        self.wait(self.resource.post_bundle(BUNDLE / "resource"), 45)
        self.wait(self.controller.post_connection(), 15)
        self.capture()
        if not self.tasker.bind(self.resource, self.controller) or not self.tasker.inited:
            raise RuntimeError("720P 战斗服务控制器绑定失败")
        self.bound = True
        self._bind_engine(front)

    def _bind_engine(self, front):
        from . import stage_actions

        if self.engine == "python":
            from .callbacks import Callbacks

            self.callbacks = Callbacks(self)
            self.callbacks.register(ENTRY, ACTION)
            stage_actions.register(self.callbacks)
        else:
            self._start_reference(front)
        actions = {ACTION, *stage_actions.ACTIONS}
        if ENTRY not in self.resource.custom_recognition_list or not actions.issubset(self.resource.custom_action_list):
            raise RuntimeError("720P 战斗回调缺失")
        required = {
            "AutoFight", SLEEP, "ProtocolSpaceTouchStartPrompt", "__AutoFightRecognitionScreen", "WarEchoFightSuccessText",
            TRIAL_FINISH, TRIAL_BACKGROUND, TRIAL_CLOSE, TRIAL_TARGET,
            TRIAL_START, TRIAL_TEAM, TRIAL_CONFIRM, "TrialOfSwordmancyStartTrialButton",
            "InTeam", "YellowConfirmButtonType2", TRIAL_WIN, TRIAL_LOSS, "TrialOfSwordmancyFightFinishButton",
            "WhiteConfirmButtonType1", "WhiteCancelButton", "CheckOperationFailedText",
            EXIT_TOUCH, EXIT_FAILED, EXIT_MOVE, EXIT_LOST, REWARD_PAGE, REWARD_CONFIRM,
            "InNoticeRewards", "GrayCancelButton", "YellowConfirmButtonType1", "CommonSanityText",
            "WarEchoFightFinished", "UmbralMonumentFightFinished", "ProtocolSpaceFightStartWait",
            "WarEchoTouchObjective", "UmbralMonumentTouchObjective", *stage_actions.REQUIRED_NODES,
        }
        for path in APPROACHES.values():
            required.update(node for node in path if node)
        for nodes in OBSERVATIONS.values():
            required.update(nodes)
        missing = required.difference(self.resource.node_list)
        if missing:
            raise RuntimeError(f"720P 副本节点缺失 {sorted(missing)}")
        self.defaults = (self.resource.get_node_data("AutoFight") or {}).get("attach")
        if self.defaults != DEFAULT_ATTACH or any(type(self.defaults[k]) is not type(v) for k, v in DEFAULT_ATTACH.items()):
            raise RuntimeError("720P 战斗参数与版本不匹配")
        self.guard()

    def _start_reference(self, front):
        if not (BUNDLE / "agent/go-service.exe").is_file():
            raise RuntimeError("未安装 720P 对照服务，请使用 --with-reference 补装或选择 Python 引擎")
        from maa.agent_client import AgentClient

        self.client = AgentClient()
        if not self.client.bind(self.resource) or not self.client.identifier:
            raise RuntimeError("720P 战斗客户端绑定失败")
        user_dir = LOGS / "go-service"
        user_dir.mkdir(exist_ok=True)
        env = dict(
            os.environ,
            PI_CONTROLLER=json.dumps(front),
            PI_USER_DATA_DIR=str(user_dir),
            PI_CLIENT_LANGUAGE=self.language,
        )
        self.agent = subprocess.Popen(
            [str(BUNDLE / "agent/go-service.exe"), self.client.identifier],
            cwd=BUNDLE,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=sys.stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if not self.client.connect():
            raise RuntimeError("720P 战斗服务连接失败")

    def wait(self, job, limit=None, *, poll_interval=0.025, capture=False):
        if not job.job_id:
            raise RuntimeError("720P 战斗服务未接受任务")
        start = time.monotonic()
        while not job.done:
            self.guard()
            if self.callbacks is not None and self.callbacks.failure is not None:
                raise self.callbacks.failure
            if self.agent is not None and self.agent.poll() is not None:
                raise RuntimeError("720P 战斗服务意外退出")
            if limit is not None and time.monotonic() - start > limit:
                raise TimeoutError("720P 战斗服务任务超时")
            time.sleep(poll_interval)
        self.guard()
        if self.callbacks is not None and self.callbacks.failure is not None:
            raise self.callbacks.failure
        if not job.succeeded:
            if capture and job.failed and not self.tasker.stopping:
                raise FrameUnavailable(f"720P 截图任务失败 ({job.job_id})")
            raise RuntimeError(f"720P 战斗服务任务失败或取消 ({job.job_id})")
        return job

    def capture(self):
        # The Python loop also captures inside its action callback. Avoid adding a full 25 ms per frame.
        interval = 0.002 if self.engine == "python" else 0.025
        job = self.wait(self.controller.post_screencap(), 8, poll_interval=interval, capture=True)
        try:
            image = job.get()
        except RuntimeError as exc:
            self.guard()
            if self.tasker.stopping or str(exc) != "Failed to get cached image.":
                raise
            raise FrameUnavailable("720P 截图缓存暂时不可用") from exc
        if image is None or image.size == 0:
            self.guard()
            if self.tasker.stopping:
                raise InterruptedError("720P 战斗已停止")
            raise FrameUnavailable("720P 截图任务未返回画面")
        if self.controller.resolution != SIZE or image.shape[:2] != SIZE[::-1]:
            raise RuntimeError("720P 仅支持原生 1280×720，截图尺寸不符")
        return image

    def probe(self):
        from maa.pipeline import JCustomRecognition, JRecognitionType

        # Entry may acquire two more frames through the same controller. Never run an action here.
        job = self.tasker.post_recognition(JRecognitionType.Custom, JCustomRecognition(ENTRY), self.capture())
        detail = self.wait(job, 20).get()
        if not detail or not detail.nodes or detail.nodes[-1].recognition is None:
            raise RuntimeError("720P 开战识别无结果")
        node = detail.nodes[-1]
        return bool(node.completed and node.recognition.hit)

    def run(self, operation, attach=None):
        self.guard()
        if self.agent is not None and (self.agent.poll() is not None or not self.client.connected):
            raise RuntimeError("720P 服务已断开")
        # Discard finished Maa jobs only. Temporal voting state stays alive across polls.
        self.tasker.clear_cache()
        if operation == "observe":
            return "combat" if self.probe() else "idle"
        entry = HOLDER
        if operation in APPROACHES:
            entry, overrides, results = _approach(operation)
        elif operation == "trial_prepare":
            overrides, results = _prepare_trial()
        elif operation == "trial_result":
            # Keep the original finish gate and recognition order. The host owns retry and leave.
            results = {TRIAL_WIN: "won", TRIAL_LOSS: "lost"}
            overrides = {node: _observe_only() for node in results}
            overrides[HOLDER] = {"next": [TRIAL_FINISH]}
            overrides[TRIAL_FINISH] = {**_observe_only(), "next": list(results)}
        elif operation == "space_fight":
            if set(attach) != set(self.defaults):
                raise ValueError("720P 协议空间战斗配置不完整")
            overrides, results = _space_fight(attach)
        elif operation in {"fight", "trial_guarded_fight"}:
            if set(attach) - {"pause_exit_nodes"} != set(self.defaults):
                raise ValueError("720P 战斗配置不完整")
            results = {}
            overrides = {"AutoFight": {"attach": attach}}
            if TRIAL_FINISH in attach.get("pause_exit_nodes", ()):
                results[TRIAL_FINISH] = "settled"
                overrides[TRIAL_FINISH] = _observe_only()
                if operation == "fight":
                    # Require both original templates on the same frame. Only the matched X is clickable.
                    results[TRIAL_TARGET] = "trial_close"
                    overrides[TRIAL_TARGET] = {
                        **_observe_only(), "recognition": "And", "all_of": [TRIAL_BACKGROUND, TRIAL_CLOSE],
                        "box_index": 1, "action": "Custom", "custom_action": "RepeatUntilNotFoundAction",
                        "custom_action_param": {"action": "Click", "wait_node": TRIAL_BACKGROUND},
                    }
                results[TRIAL_BACKGROUND] = "trial_wait"
                overrides[TRIAL_BACKGROUND] = _observe_only()
            elif operation == "trial_guarded_fight":
                raise ValueError("缺少演算退出节点")
            results["AutoFight"] = "finished"
        elif operation in OBSERVATIONS:
            results = OBSERVATIONS[operation]
            # Use the original recognition tree only. Never inherit interaction or follow-up actions.
            overrides = {node: _observe_only() for node in results}
        else:
            raise ValueError(operation)
        if entry == HOLDER and HOLDER not in overrides:
            overrides[HOLDER] = {"next": [*results, SLEEP]}
        if operation in OBSERVATIONS:
            # The host owns the polling interval. Do not add the holder's default delay to each poll.
            overrides[HOLDER].update(pre_delay=0, post_delay=0)
            if operation.startswith("confirm"):
                overrides[SLEEP] = {"pre_delay": 0, "post_delay": 0}
        self.guard()
        job = self.tasker.post_task(entry, overrides)
        detail = self.wait(job, 25 if operation in OBSERVATIONS else None).get()
        if not detail or not detail.node_id_list:
            raise RuntimeError("720P 任务无节点记录")
        selected = self.tasker.get_node_detail(detail.node_id_list[-1])
        if selected and selected.completed and selected.action and selected.action.success:
            if selected.name in results:
                return results[selected.name]
            if selected.name == SLEEP:
                # Historical votes must not override a current prompt. Only probe when both nodes miss.
                if operation.startswith(("challenge", "confirm")) and self.probe():
                    return "combat"
                return "idle"
        raise RuntimeError("720P 未返回有效战斗节点")

    def close(self):
        try:
            if self.bound:
                # post_stop clears queued controller actions and auto-releases tracked keys and contacts.
                stop = self.tasker.post_stop()
                until = time.monotonic() + 7
                while stop.job_id and not stop.done and time.monotonic() < until:
                    time.sleep(0.025)
                if not stop.job_id or not stop.succeeded:
                    raise RuntimeError("720P 停止未确认")
        finally:
            try:
                if self.client is not None and self.client.connected:
                    self.client.disconnect()
            finally:
                if self.agent is not None:
                    with suppress(subprocess.TimeoutExpired):
                        self.agent.wait(timeout=2)
                    if self.agent.poll() is None:
                        self.agent.terminate()
                        self.agent.wait(timeout=2)
