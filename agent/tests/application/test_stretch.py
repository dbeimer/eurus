from eurus.application.stretch import REST, Stretch


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def worked(stretch, clock, seconds, step=600):
    for _ in range(int(seconds // step)):
        clock.now += step
        stretch.seen()


def test_one_nudge_after_hours_in_a_row_and_not_again_until_as_long_has_passed():
    clock = Clock()
    stretch = Stretch(3 * 3600, clock)
    worked(stretch, clock, 2.9 * 3600)
    assert stretch.due() is None
    worked(stretch, clock, 1200)
    assert round(stretch.due()) == 3
    assert stretch.due() is None  # said once
    worked(stretch, clock, 2 * 3600)
    assert stretch.due() is None  # they chose to go on: nothing for a good while
    worked(stretch, clock, 3600)
    assert stretch.due() is not None


def test_a_break_starts_the_count_again_and_an_absent_user_is_not_nudged():
    clock = Clock()
    stretch = Stretch(3 * 3600, clock)
    worked(stretch, clock, 2 * 3600)
    clock.now += REST  # lunch
    assert stretch.due() is None
    stretch.seen()
    worked(stretch, clock, 2 * 3600)
    assert stretch.due() is None
    clock.now += 4 * 3600  # left without a word: nobody to tell
    assert stretch.due() is None


def test_zero_turns_it_off():
    clock = Clock()
    stretch = Stretch(0, clock)
    worked(stretch, clock, 10 * 3600)
    assert stretch.due() is None
