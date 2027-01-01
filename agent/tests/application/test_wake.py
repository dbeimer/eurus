import pytest

from eurus.application.wake import ASLEEP, AWAKE, WakeState


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def wake(clock):
    changes = []
    state = WakeState(aliases=["euros"], clock=clock, on_change=changes.append)
    state.changes = changes
    return state


@pytest.mark.parametrize(
    "text",
    [
        "Eurus, ¿qué hora es?",
        "oye, Eurus, apaga la música",
        "Eurus",
        "¿me oyes bien desde ahí, Eurus?",
    ],
)
def test_detection_plus_name_lead_or_tail_wakes(wake, text):
    wake.detected()
    assert wake.accepts_turn(text) and wake.state == AWAKE and wake.changes == [AWAKE]


def test_detection_with_name_mid_phrase_stays_asleep(wake):
    wake.detected()
    assert not wake.accepts_turn("ayer le pregunté a Eurus por el tiempo y acertó")
    assert wake.state == ASLEEP
    # the failed candidate is spent: a later addressed turn without detection is not attended
    assert not wake.accepts_turn("Eurus, ¿qué hora es?")


def test_turn_without_detection_is_dropped(wake):
    assert not wake.accepts_turn("Eurus, ¿qué hora es?") and wake.changes == []


def test_without_acoustic_model_the_transcript_alone_decides(wake):
    wake.acoustic = False
    assert not wake.accepts_turn("le pregunté a Eurus por el tiempo")
    assert not wake.accepts_turn("¿a qué hora cenamos?")
    assert wake.accepts_turn("Euros, ¿qué hora es?") and wake.changes == [AWAKE]


def test_candidate_expires_after_three_seconds(wake, clock):
    wake.detected()
    clock.now += 3.1
    assert not wake.accepts_turn("Eurus, ¿qué hora es?")


def test_sleeps_after_silence_but_not_while_speaking_or_thinking(wake, clock):
    wake.set_awake(True)
    clock.now += 119
    wake.tick()
    assert wake.awake
    clock.now += 1
    wake.tick("speaking")  # Eurus talking: no sleep, and the timer restarts from its speech
    wake.tick("thinking")
    assert wake.awake
    clock.now += 119
    wake.tick()
    assert wake.awake
    clock.now += 1
    wake.tick()
    assert wake.state == ASLEEP and wake.changes == [AWAKE, ASLEEP]


def test_user_turn_restarts_timer_and_ignored_turn_does_not(wake, clock):
    wake.set_awake(True)
    clock.now += 100
    wake.user_turn()
    clock.now += 100
    wake.tick()
    assert wake.awake
    wake.user_turn()
    wake.turn_ignored()  # stay_silent: the timer keeps counting from the turn before
    clock.now += 20
    wake.tick()
    assert wake.state == ASLEEP


def test_reply_window_closes_without_a_turn(wake, clock):
    wake.agent_speech_done(expects_reply=False)
    assert wake.state == ASLEEP
    wake.agent_speech_done(expects_reply=True)
    assert wake.awake
    clock.now += 14
    wake.tick()
    assert wake.awake
    clock.now += 1
    wake.tick()
    assert wake.state == ASLEEP


def test_open_question_holds_sleep_and_reply_continues_awake(wake, clock):
    wake.agent_speech_done(expects_reply=True)
    assert wake.accepts_turn("sí, adelante")
    wake.user_turn()
    clock.now += 60
    wake.tick()
    assert wake.awake  # normal timer now, not the 15 s window
    clock.now += 60
    wake.tick()
    assert wake.state == ASLEEP


def test_question_while_awake_blocks_the_timer_until_the_window_ends(wake, clock):
    wake.set_awake(True)
    clock.now += 115
    wake.agent_speech_done(expects_reply=True)
    clock.now += 10
    wake.tick()
    assert wake.awake
    clock.now += 5
    wake.tick()  # window over, Eurus was awake already: back to the normal timer
    assert wake.awake


def test_set_awake_both_ways_and_sleep_requested(wake):
    wake.set_awake(True)
    assert wake.awake
    wake.set_awake(False)
    assert wake.state == ASLEEP
    wake.set_awake(True)
    wake.sleep_requested()
    assert wake.changes == [AWAKE, ASLEEP, AWAKE, ASLEEP]


def test_classifier_verdict_overrides_the_name_position_rule(wake):
    wake.acoustic = False
    assert wake.mentioned("oye, ¿qué opinas tú, Eurus, de esto?")
    assert not wake.mentioned("¿a qué hora cenamos?")
    assert not wake.accepts_turn("Eurus es muy lento", addressed=False)  # rule would wake
    assert wake.accepts_turn("oye, ¿qué opinas tú, Eurus, de esto?", addressed=True)
    assert wake.state == AWAKE


def test_the_users_voice_holds_sleep_across_the_limit(wake, clock):
    wake.set_awake(True)
    clock.now += 118
    wake.tick(user_speaking=True)  # starts talking two seconds before the limit
    clock.now += 4
    wake.tick(user_speaking=True)
    assert wake.awake  # past the limit, mid-sentence
    clock.now += 3
    wake.tick()  # stopped: the turn is still being closed and transcribed
    assert wake.awake
    wake.user_turn()
    clock.now += 119
    wake.tick()
    assert wake.awake
    clock.now += 1
    wake.tick()
    assert wake.state == ASLEEP


def test_a_voice_that_was_not_for_eurus_holds_but_does_not_restart_the_timer(wake, clock):
    wake.set_awake(True)
    clock.now += 100
    wake.tick(user_speaking=True)
    wake.user_turn()
    wake.tick("thinking")
    wake.turn_ignored()  # stay_silent: the television, someone else
    wake.tick("thinking")  # what is left of that turn restarts nothing
    clock.now += 20
    wake.tick()
    assert wake.state == ASLEEP


def test_thinking_counts_as_activity(wake, clock):
    wake.set_awake(True)
    wake.user_turn()
    clock.now += 200
    wake.tick("thinking")  # a long piece of work
    clock.now += 100
    wake.tick()  # back to listening without a word: the silence starts now
    assert wake.awake
