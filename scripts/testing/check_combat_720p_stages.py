"""Replay 720p Protocol Space and Trial of Swordmancy pipelines offline.

Run from the project root after installing the 720p SDK and resources.
    .venv/Scripts/python.exe -I -B -X utf8 -u scripts/testing/check_combat_720p_stages.py
    .venv/Scripts/python.exe -I -B -X utf8 -u scripts/testing/check_combat_720p_stages.py --language zh_tw

Synthetic frames use bundled templates and an in-memory controller. No game window,
desktop input or Go service is used. The parent keeps the temporary SDK log directory
alive until the child exits and releases its DLLs.

The touch prompt (触碰), claim prompt (领取) and failure text (行动失败) use template
markers in their original OCR regions. These cases verify the stage logic for both
language settings without measuring recognition accuracy for those words. Sanity
recognition keeps the original icon, relative ROI, digit OCR and FocusOCRAction.

Each SPACE_TRACE records the completed nodes, substitutions, events, coordinates
and transitions. Check the exit code and final SPACE_REPLAY_OK after all assertions.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]
CLICK = [('down', 0), ('up', 0)]
ALT_CLICK = [('key_down', 18), *CLICK, ('key_up', 18)]
INTERACT = [('click_key', 70)]
MARKER = 'ProtocolSpace/RetreatSpace.png'
PROMPT = 'ProtocolSpaceTouchStartPrompt'
FAILURE = 'CheckOperationFailedText'


def require(condition, *details):
    if not condition:
        raise AssertionError(details)


def marker(roi):
    # Replace only the text inside its original ROI with a deterministic, removable cue.
    return {'recognition': 'TemplateMatch', 'template': MARKER, 'roi': roi, 'threshold': 0.98}


def frames(images):
    import cv2
    import numpy as np

    def paste(frame, name, x, y):
        path = images / name
        tile = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        require(tile is not None, path)
        h, w = tile.shape[:2]
        require(x + w <= 1280 and y + h <= 720, name, x, y, w, h)
        frame[y:y + h, x:x + w] = tile
        return x, y, w, h

    # Avoid degenerate all-black patches under the green-mask template matcher.
    blank = np.random.default_rng(1228).integers(12, 28, (720, 1280, 3), dtype=np.uint8)
    space = blank.copy()
    paste(space, MARKER, 42, 38)
    touch = space.copy()
    prompt_box = paste(touch, MARKER, 865, 441)
    started = space.copy()
    paste(started, 'ProtocolSpace/SpaceResart.png', 32, 241)
    popup = touch.copy()
    popup_box = paste(popup, 'Common/Button/CloseButtonType4.png', 1084, 218)
    failed = blank.copy()
    paste(failed, MARKER, 610, 78)

    # Keep CommonSanityText's real And, relative ROI and digit OCR, including FocusOCRAction.
    # MapMind is 26x21. The second ROI begins at (1050, 12) and extends to (1136, 43).
    sanity = space.copy()
    paste(sanity, 'SceneManager/MapMind.png', 1020, 17)
    cv2.putText(sanity, '120', (1060, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.83,
                (255, 255, 255), 2, cv2.LINE_AA)
    reward = sanity.copy()
    paste(reward, 'InScene/NoticeRewardsIcon.png', 604, 62)
    confirm = sanity.copy()
    # ColorMatch defaults to RGB. YellowButtonBackground uses OpenCV HSV with hue 28..29.
    confirm[428:490, 370:578] = (68, 68, 69)
    paste(confirm, 'Common/Button/CancelButtonType2.png', 512, 446)
    confirm[428:490, 680:896] = (0, 240, 255)
    paste(confirm, 'Common/Button/YellowConfirmButtonType1.png', 825, 448)
    unrelated = confirm.copy()
    paste(unrelated, MARKER, 610, 78)

    start = blank.copy()
    start_box = paste(start, 'TrialOfSwordmancy/StartTrialButton.png', 986, 628)
    team = blank.copy()
    paste(team, 'ProtocolSpace/TeamChooseIcon.png', 25, 23)
    team[600:664, 924:1164] = (0, 240, 255)
    team_box = paste(team, 'Common/Button/YellowConfirmButtonType2.png', 1110, 620)
    background = blank.copy()
    paste(background, 'TrialOfSwordmancy/ChallengeBackground.png', 375, 211)
    target = background.copy()
    close_box = paste(target, 'Common/Button/CloseButtonType4.png', 1084, 218)
    close_only = blank.copy()
    paste(close_only, 'Common/Button/CloseButtonType4.png', 1084, 218)

    def finish(frame):
        # Intersection of the private finish ROI and WhiteConfirmButtonType1's fast ROI.
        result = frame.copy()
        paste(result, 'Common/Button/WhiteConfirmButtonType1.png', 698, 626)
        return result

    won = finish(blank)
    won[608:670, 375:569] = (253, 253, 255)
    paste(won, 'Common/Button/CancelButtonType1.png', 505, 624)
    return {
        'blank': blank, 'space': space, 'touch': touch, 'started': started, 'popup': popup,
        'failed': failed, 'reward': reward, 'confirm': confirm, 'unrelated': unrelated,
        'start': start, 'team': team, 'background': background, 'target': target,
        'close_only': close_only, 'settled': finish(target), 'won': won, 'lost': finish(failed),
    }, {'touch': prompt_box, 'popup': popup_box, 'start': start_box, 'team': team_box, 'close': close_box}


def replay(work, language):
    sys.path[:0] = [str(ROOT / 'src'), str(SCRIPT.parent)]
    from check_combat_720p import balanced, fixture
    from combat_720p import native as n
    from combat_720p.config import DEFAULT_ATTACH

    n.LOGS = work / 'maa'
    n.load_bindings()
    from maa.controller import CustomController

    pictures, boxes = frames(n.BUNDLE / 'resource/image')
    controller = fixture(CustomController, direct_click_key=True)
    raw_capture, raw_down = controller.screencap, controller.touch_down
    start_time = time.monotonic()
    deadline = start_time + 100
    scene = 'startup'
    points = []
    transitions = []
    captured = []
    completed = []

    def guard():
        if time.monotonic() >= deadline:
            raise TimeoutError((scene, 'deadline', controller.events, captured[-5:]))

    def capture():
        # Advance only after real SDK actions reach the memory controller. Repeated frames
        # for wait_freezes and arbitrary CPU/GPU latencies cannot advance the scene by time.
        count = len(controller.events)
        if transitions and count >= transitions[0][0]:
            _, frame_name = transitions.pop(0)
            controller.image = pictures[frame_name]
            captured.append((count, frame_name))
        return raw_capture()

    def down(contact, x, y, pressure):
        points.append((x, y))
        return raw_down(contact, x, y, pressure)

    controller.screencap = capture
    controller.touch_down = down
    session = n.Session(controller, guard, language, engine='python')
    real_post = session.tasker.post_task
    trial = {**DEFAULT_ATTACH, 'pause_exit_nodes': [n.TRIAL_FINISH]}
    prompt = marker([755, 330, 297, 312])
    fail_text = {FAILURE: marker([520, 0, 240, 180])}
    exit_text = {n.EXIT_TOUCH: {'recognition': 'And', 'all_of': [n.SPACE, prompt], 'box_index': 1}}
    space_entry = n.APPROACHES['approach'][0]

    def case(name, operation, initial, expected, route, *, events=(), clicks=(), changes=(), replacements=None):
        """Check one Session.run call, including the terminal node and exact controller events.

        Each change is (cumulative event count, next frame name). A click consists of
        two events. Each entry in clicks names the template box for one mouse down.
        Omitting events asserts that the stage consumed no keyboard or mouse input.
        """
        nonlocal scene, deadline
        scene = name
        begin = time.monotonic()
        deadline = begin + 30
        require(not controller.events and not transitions, name, 'residual input', controller.events)
        points.clear()
        captured.clear()
        controller.image = pictures[initial]
        transitions.extend(changes)
        jobs = []
        print('BEGIN', name, flush=True)

        def post(entry, pipeline_override):
            overrides = dict(pipeline_override)
            for node, recognition in (replacements or {}).items():
                require(node in session.resource.node_list, name, 'missing node', node)
                require(set(recognition) <= {'recognition', 'template', 'roi', 'threshold', 'all_of', 'box_index'},
                        name, 'only recognition may be substituted', node)
                overrides[node] = {**overrides.get(node, {}), **recognition}
            job = real_post(entry, overrides)
            jobs.append(job)
            return job

        settings = trial if operation in ('fight', 'trial_guarded_fight') else DEFAULT_ATTACH
        with patch.object(session.tasker, 'post_task', new=post):
            result = session.run(operation, dict(settings))
        require(len(jobs) == 1, name, 'unexpected number of tasks', len(jobs))
        nodes = jobs[0].get().nodes
        history = [node.name for node in nodes if node.completed and node.action is not None]
        actual = controller.events.copy()
        row = dict(scene=name, result=result, nodes=history, events=actual, points=points,
                   transitions=captured, substitutions=list(replacements or {}),
                   elapsed_ms=round((time.monotonic() - begin) * 1000))
        print('SPACE_TRACE', json.dumps(row, ensure_ascii=False), flush=True)
        require(result == expected, name, 'result', result, expected)
        require(history and history[-1] == route[-1], name, 'terminal node', history, route)
        # Nested context.run_action calls may add helper nodes. All top-level stage branches matter.
        path = [node for node in history if node.startswith(('ProtocolSpace', 'TrialOfSwordmancy'))
                or node in ('AutoFight', n.SLEEP, n.SPACE)]
        require(path == list(route), name, 'branch', path, route)
        require(balanced(actual) and actual == list(events), name, 'input', actual, events)
        require(not transitions and captured == list(changes), name, 'transition', captured, changes)
        require(len(points) == len(clicks), name, 'click count', points, clicks)
        for (x, y), key in zip(points, clicks):
            left, top, w, h = boxes[key]
            require(left <= x < left + w and top <= y < top + h, name, 'wrong target', key, (x, y), boxes[key])
        controller.events.clear()
        completed.append(name)

    try:
        session.start()
        require(session.callbacks is not None and session.agent is None and not controller.events, 'startup')
        case('space.enter', 'space', 'space', 'space', [n.SPACE])
        case('space.prompt', 'challenge', 'touch', 'touch', [n.TOUCH], replacements={PROMPT: prompt})
        case('space.popup_touch', 'approach', 'popup', 'started',
             [space_entry, n.APPROACHES['approach'][1], n.TOUCH, 'ProtocolSpaceFightStartWait', n.STARTED],
             events=[*CLICK, *ALT_CLICK], clicks=['popup', 'touch'], changes=[(2, 'touch'), (6, 'started')],
             replacements={PROMPT: prompt})
        case('space.confirm_resume', 'confirm', 'started', 'started', [n.STARTED])
        case('space.already_started', 'approach', 'started', 'started', [space_entry, n.STARTED])
        case('space.failed', 'space_fight', 'failed', 'failed', [n.EXIT_FAILED], replacements=fail_text)
        case('trial.start_team', 'trial_prepare', 'start', 'prepared', [n.TRIAL_START, n.TRIAL_TEAM, n.TRIAL_CONFIRM],
             events=CLICK * 2, clicks=['start', 'team'], changes=[(2, 'team'), (4, 'target')])
        case('trial.team_retry', 'trial_prepare', 'team', 'prepared', [n.TRIAL_TEAM, n.TRIAL_CONFIRM],
             events=CLICK * 2, clicks=['team', 'team'], changes=[(4, 'target')])
        case('trial.after_confirmation', 'trial_prepare', 'target', 'prepared', [n.TRIAL_BACKGROUND])
        case('trial.background_only', 'fight', 'background', 'trial_wait', [n.TRIAL_BACKGROUND])
        case('trial.close_only', 'fight', 'close_only', 'idle', [n.SLEEP])
        case('trial.close', 'fight', 'target', 'trial_close', [n.TRIAL_TARGET],
             events=CLICK, clicks=['close'], changes=[(2, 'blank')])
        case('trial.guard_no_second_click', 'trial_guarded_fight', 'target', 'trial_wait', [n.TRIAL_BACKGROUND])
        case('trial.settlement_priority', 'fight', 'settled', 'settled', [n.TRIAL_FINISH])
        case('trial.guarded_settlement', 'trial_guarded_fight', 'settled', 'settled', [n.TRIAL_FINISH])
        case('trial.win', 'trial_result', 'won', 'won', [n.TRIAL_FINISH, n.TRIAL_WIN])
        case('trial.loss', 'trial_result', 'lost', 'lost', [n.TRIAL_FINISH, n.TRIAL_LOSS], replacements=fail_text)
        case('space.reward_resume', 'space_fight', 'reward', 'reward', [n.REWARD_PAGE])
        case('space.f_to_reward', 'space_fight', 'touch', 'reward', [n.EXIT_TOUCH, n.REWARD_PAGE],
             events=INTERACT, changes=[(1, 'reward')], replacements=exit_text)
        case('space.f_to_confirmation', 'space_fight', 'touch', 'reward_confirm', [n.EXIT_TOUCH, n.REWARD_CONFIRM],
             events=INTERACT, changes=[(1, 'confirm')], replacements=exit_text)
        # The same generic button pair before F must never supersede an actual failure.
        case('space.dialog_before_f', 'space_fight', 'unrelated', 'failed', [n.EXIT_FAILED],
             replacements={**fail_text, **exit_text})
    except Exception:
        print('SPACE_FAILED', scene, 'events', controller.events, 'points', points,
              'frames', captured, 'pending', transitions, file=sys.stderr, flush=True)
        raise
    finally:
        session.close()
    require(not controller.events, 'unexpected shutdown input', controller.events)
    print('SPACE_REPLAY_OK', language, len(completed), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=('zh_cn', 'zh_tw'), default='zh_cn')
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker is not None:
        require(Path.cwd() == args.worker.resolve() and Path.cwd().name.startswith('space-replay-'), 'isolated cwd')
        replay(Path.cwd(), args.language)
        return 0
    with tempfile.TemporaryDirectory(prefix='space-replay-') as temp:
        command = [sys.executable, '-I', '-B', '-X', 'utf8', '-u', str(SCRIPT),
                   '--worker', temp, '--language', args.language]
        return subprocess.run(command, cwd=temp, stdin=subprocess.DEVNULL, timeout=240).returncode


if __name__ == '__main__':
    sys.exit(main())
