"""Exercise one implementation or compare both with memory controllers, never a game window."""

import argparse
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from itertools import zip_longest
from pathlib import Path

SCRIPT = Path(__file__).resolve()
TRACE_PREFIX = b"COMBAT_720P_TRACE "
BLANK_OPERATIONS = (
    "space", "observe", "challenge", "confirm",
    "challenge_war_echo", "confirm_war_echo", "challenge_umbral", "confirm_umbral", "trial_guarded_fight", "fight",
)
LEVEL_LABELS = ("levels", "synthetic", "empty")


def balanced(events):
    """Each contact and key must be down exactly once before its corresponding up."""
    held = set()
    for kind, code in events:
        if kind == "click_key":
            continue
        if kind not in ("down", "up", "key_down", "key_up"):
            return False
        token = (kind.startswith("key_"), code)
        if kind.endswith("down") == (token in held):
            return False
        if kind.endswith("down"):
            held.add(token)
        else:
            held.remove(token)
    return not held


def first_difference(reference, python):
    """Compare just the replay protocol, excluding timings, native logs and job IDs."""
    for index, (left, right) in enumerate(zip_longest(reference, python)):
        if left is None or right is None or left["scene"] != right["scene"]:
            return f"scene[{index}]", left and left["scene"], right and right["scene"]
        scene = left["scene"]
        if left["result"] != right["result"]:
            return f"{scene}.result", left["result"], right["result"]
        for offset, (a, b) in enumerate(zip_longest(left["events"], right["events"])):
            if a != b:
                return f"{scene}.events[{offset}]", a, b
        if left["balanced"] != right["balanced"]:
            return f"{scene}.balanced", left["balanced"], right["balanced"]
    return None


def complete_trace(records, args):
    expected = [f"blank.{name}" for name in BLANK_OPERATIONS]
    if args.image:
        expected.append("image.observe")
    if args.level_fixture:
        expected.append("fixture.space")
        expected.extend(f"fixture.{name}.observe" for name in LEVEL_LABELS)
        expected.append("fixture.fight")
    expected.extend(("trial.exit", "trial.operator3", "cancel", "close"))
    return [row["scene"] for row in records] == expected and all(
        row["balanced"] and balanced(row["events"])
        and (not row["scene"].startswith("blank.") or (row["result"] == "idle" and not row["events"]))
        for row in records
    )


def compare(args):
    traces = {}
    failures = []
    with tempfile.TemporaryDirectory(prefix="combat-720p-") as scratch:
        # Snapshot each optional input once. Both runs see the same bytes even if the original changes.
        options = ["--language", args.language]
        for option, source in (("--image", args.image), ("--level-fixture", args.level_fixture)):
            if source:
                sample = Path(scratch) / option[2:]
                sample.write_bytes(source.read_bytes())
                options.extend((option, str(sample)))
        for engine in ("reference", "python"):
            work = Path(scratch) / engine
            work.mkdir()
            command = [
                sys.executable, "-I", "-B", "-X", "utf8", "-u", str(SCRIPT),
                "--trace-child", "--engine", engine, *options,
            ]
            child = subprocess.run(command, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
            records = [
                json.loads(line[len(TRACE_PREFIX):])
                for line in child.stdout.splitlines() if line.startswith(TRACE_PREFIX)
            ]
            traces[engine] = records
            if child.returncode or not complete_trace(records, args):
                tail = child.stderr.decode("utf-8", errors="replace")[-1200:]
                failures.append(f"{engine} incomplete (exit {child.returncode}) {tail}")
    difference = first_difference(traces["reference"], traces["python"])
    if difference:
        path, left, right = difference
        print(f"COMPARE_DIFF {path} reference={left!r} python={right!r}", file=sys.stderr)
    for failure in failures:
        print(failure, file=sys.stderr)
    if difference or failures:
        return 1
    print("COMPARE_OK", args.language, len(traces["reference"]), "matching replay scenes")
    return 0


def fixture(controller_class, *, direct_click_key=False):
    class MemoryController(controller_class):
        def __init__(self):
            import numpy as np

            self.image = np.zeros((720, 1280, 3), dtype=np.uint8)
            self.events = []
            self.black_after = None
            super().__init__()

        def get_features(self):
            flags = super().get_features()
            if direct_click_key:
                from maa.define import MaaControllerFeatureEnum

                # Keep mouse contact IDs. Compare ClickKey directly rather than SDK-generated key down/up.
                flags &= ~int(MaaControllerFeatureEnum.UseKeyboardDownAndUpInsteadOfClick)
            return flags

        def connect(self):
            return True

        def request_uuid(self):
            return "okef-combat-720p-offline"

        def screencap(self):
            if self.black_after == 0:
                self.image.fill(0)
                self.black_after = None
            elif self.black_after is not None:
                self.black_after -= 1
            return self.image.copy()

        def click_key(self, keycode):
            self.events.append(("click_key", keycode))
            return True

        def touch_down(self, contact, *args):
            self.events.append(("down", contact))
            return True

        def touch_up(self, contact):
            self.events.append(("up", contact))
            return True

        def key_down(self, keycode):
            self.events.append(("key_down", keycode))
            return True

        def key_up(self, keycode):
            self.events.append(("key_up", keycode))
            return True

        def unsupported(self, *args):
            self.events.append(("unexpected", args))
            return False

        click = swipe = touch_move = start_app = stop_app = input_text = unsupported

    return MemoryController()


def clear_hud_votes(session, controller):
    # Blank pixels alone do not clear either analyzer's last five votes. Probe without dispatching any action.
    controller.black_after = None
    controller.image.fill(0)
    for _ in range(5):
        result = session.run("observe")
    if result != "idle" or controller.events:
        raise AssertionError(("Expected clean HUD before next fixture", result, controller.events))


def memory_worker(language, engine):
    from combat_720p import native, worker

    def make_controller(_hwnd):
        from maa.controller import CustomController

        return fixture(CustomController)

    def make_guard(_hwnd, _pid, closed):
        def guard():
            if closed.is_set():
                raise InterruptedError()

        return guard

    sys.argv[1:] = ["0", "0", language]
    worker.make_guard = make_guard
    native.win32_controller = make_controller
    return worker.main(engine)


def check_pipe(language, defaults, engine, isolated=False):
    command = [
        sys.executable, "-I", "-B", "-X", "utf8", "-u", str(SCRIPT),
        "--language", language, "--engine", engine, "--memory-worker",
    ]
    if isolated:
        command.append("--trace-child")
    process = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW
    )
    messages = queue.Queue()

    def read():
        for line in process.stdout:
            messages.put(line)
        messages.put(b"")

    threading.Thread(target=read, daemon=True).start()
    try:
        for expected in ("ready", "idle"):
            if expected == "idle":
                process.stdin.write(json.dumps({"operation": "fight", "attach": defaults}).encode() + b"\n")
                process.stdin.flush()
            response = json.loads(messages.get(timeout=120 if expected == "ready" else 75))
            if response != {"result": expected}:
                raise AssertionError(response)
        process.stdin.close()
        if process.wait(timeout=12) != 0:
            raise AssertionError("Worker did not shut down normally")
        print("IPC_OK")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
        process.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--trace-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--language", choices=("zh_cn", "zh_tw"), default="zh_cn")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--engine", choices=("reference", "python"), default="python")
    mode.add_argument("--compare", action="store_true", help="Replay reference then python and compare scene traces")
    parser.add_argument("--image", type=Path)
    parser.add_argument(
        "--level-fixture", type=Path, help="Noncombat 16:9 HUD with Lv. text, for a synthetic transition"
    )
    args = parser.parse_args()
    if args.compare:
        if args.memory_worker or args.trace_child:
            parser.error("--compare is a parent operation")
        return compare(args)

    sys.path.insert(0, str(SCRIPT.parents[2] / "src"))
    from combat_720p import native
    from combat_720p.config import DEFAULT_ATTACH

    if args.trace_child:
        # The comparison parent keeps this temporary cwd alive until the DLLs have unloaded.
        native.LOGS = Path.cwd() / ("ipc" if args.memory_worker else "replay")
    if args.memory_worker:
        return memory_worker(args.language, args.engine)
    import numpy as np

    check_pipe(args.language, DEFAULT_ATTACH, args.engine, args.trace_child)
    native.load_bindings()
    from maa.controller import CustomController

    controller = fixture(CustomController, direct_click_key=args.trace_child)

    def record(scene, result):
        events = controller.events.copy()
        controller.events.clear()
        if args.trace_child:
            row = {"scene": scene, "result": result, "events": events, "balanced": balanced(events)}
            print("\n" + TRACE_PREFIX.decode() + json.dumps(row), flush=True)
            if not row["balanced"]:
                raise AssertionError((scene, "unbalanced or unsupported input", events))
        return events

    session = native.Session(controller, lambda: None, args.language, engine=args.engine)
    try:
        session.start()
        if args.engine == "python":
            if session.agent is not None or session.client is not None or session.callbacks is None:
                raise AssertionError("Expected local Python callbacks only")
        elif session.agent is None or session.callbacks is not None:
            raise AssertionError("Expected the reference process only")
        if session.defaults != DEFAULT_ATTACH:
            raise AssertionError(session.defaults)
        print("Connected", args.engine, args.language, session.defaults)
        for operation in BLANK_OPERATIONS:
            settings = session.defaults
            if operation == "trial_guarded_fight":
                settings = {**settings, "pause_exit_nodes": [native.TRIAL_FINISH]}
            result = session.run(operation, settings)
            print(operation, result)
            events = record(f"blank.{operation}", result)
            if result != "idle" or events:
                raise AssertionError((result, events))
        if args.image:
            import cv2

            frame = cv2.imdecode(np.fromfile(args.image, np.uint8), cv2.IMREAD_COLOR)
            if frame.shape[:2] != (720, 1280):
                raise ValueError("Expected a native 720p image")
            controller.image = frame
            result = session.run("observe")
            print("Probe", result)
            if events := record("image.observe", result):
                raise AssertionError(events)
            clear_hud_votes(session, controller)
        if args.level_fixture:
            import cv2
            from maa.pipeline import JNeuralNetworkDetect, JRecognitionType

            source = cv2.imdecode(np.fromfile(args.level_fixture, np.uint8), cv2.IMREAD_COLOR)
            controller.image = cv2.resize(source, native.SIZE, interpolation=cv2.INTER_AREA)
            result = session.run("space")
            print("Protocol space", result)
            if events := record("fixture.space", result):
                raise AssertionError(events)
            for label in LEVEL_LABELS:
                if label == "synthetic":
                    controller.image[580:690, :340] = 0
                elif label == "empty":
                    # Copy an empty segment over the full one in this particular replay, entirely in memory.
                    controller.image[647:659, 532:602] = controller.image[647:659, 604:674]
                job = session.tasker.post_recognition(
                    JRecognitionType.NeuralNetworkDetect,
                    JNeuralNetworkDetect("AutoFight/autofightv13.onnx"),
                    controller.image,
                )
                data = session.wait(job, 15).get().nodes[-1].recognition
                result = session.run("observe")
                labels = [item.label for item in data.all_results]
                print(label, labels, result)
                events = record(f"fixture.{label}.observe", result)
                if label == "empty" and ("EnergyLevelFull" in labels or "EnergyLevelEmpty" not in labels):
                    raise AssertionError("Synthetic frame does not show an empty energy bar")
                if result != ("idle" if label == "levels" else "combat") or events:
                    raise AssertionError((label, result, events))

            # Exercise the named node via the production holder. The frame changes after admission.
            def fade_to_black():
                time.sleep(3)
                controller.image = np.zeros_like(controller.image)

            if args.trace_child:
                # Four identical HUD captures then black, regardless of inference speed.
                controller.black_after = 4
            else:
                transition = threading.Thread(target=fade_to_black)
                transition.start()
            result = session.run(
                "fight", {**DEFAULT_ATTACH, "enable_attack": False, "pause_exit_nodes": ["WarEchoFightFinished"]}
            )
            if not args.trace_child:
                transition.join()
            events = record("fixture.fight", result)
            print("Native transition", result, events)
            if result != "finished" or ("down", 0) in events or controller.black_after is not None:
                raise AssertionError((result, events))
            clear_hud_votes(session, controller)
        # Bypass admission only in this memory-only test. Verify the real trial exit template and action callback.
        import cv2

        sample = native.BUNDLE / "resource/image/Common/Button/WhiteConfirmButtonType1.png"
        button = cv2.imdecode(np.fromfile(sample, np.uint8), cv2.IMREAD_COLOR)
        h, w = button.shape[:2]
        controller.image[590 : 590 + h, 360 : 360 + w] = button
        trial = {**DEFAULT_ATTACH, "enable_attack": False, "pause_exit_nodes": ["TrialOfSwordmancyFightFinish"]}
        override = {"AutoFight": {"recognition": "DirectHit", "attach": trial}}
        task = session.tasker.post_task("AutoFight", override)
        session.wait(task, 9)
        if events := record("trial.exit", {"succeeded": task.succeeded, "cancelled": task.status.cancelled}):
            raise AssertionError(events)
        print("Trial exit OK")
        if args.trace_child:
            # PC operator 3 maps to F3 (VK 114). Keep the trial image for an immediate deterministic exit.
            opening = {**trial, "start_operator": 3, "enable_attack": True}
            override = {"AutoFight": {"recognition": "DirectHit", "attach": opening}}
            task = session.tasker.post_task("AutoFight", override)
            session.wait(task, 9)
            events = record("trial.operator3", {"succeeded": task.succeeded, "cancelled": task.status.cancelled})
            if events != [("click_key", 114), ("down", 0), ("up", 0)]:
                raise AssertionError(("Expected F3 then attack down/up", events))
        controller.image.fill(0)
        task = session.tasker.post_task("AutoFight", {"AutoFight": {"recognition": "DirectHit"}})
        until = time.monotonic() + 10
        while not controller.events and not task.done and time.monotonic() < until:
            time.sleep(0.02)
        if ("down", 0) not in controller.events:
            events = record("cancel", {"succeeded": task.succeeded, "cancelled": task.status.cancelled})
            raise AssertionError(("No attack", events))
        session.wait(session.tasker.post_stop(), 12)
        events = record("cancel", {"succeeded": task.succeeded, "cancelled": task.status.cancelled})
        print("Cancelled", task.status.cancelled, events)
        if not task.status.cancelled or ("up", 0) not in events:
            raise AssertionError("Expected cancellation and mouse release")
    finally:
        session.close()
    record("close", "closed")
    print("OFFLINE_OK")


if __name__ == "__main__":
    sys.exit(main())
