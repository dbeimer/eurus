import pytest

from eurus.presentation.console.particles import render_particles


@pytest.mark.parametrize("rows", [3, 7, 13, 17])
@pytest.mark.parametrize("state", ["idle", "listening", "speaking"])
def test_particles_fit_the_terminal_and_only_use_monochrome_dots(rows, state):
    particles = render_particles(now=1.2, rows=rows, state=state, output_level=1.0)
    lines = particles.plain.splitlines()
    assert len(lines) == rows
    assert {len(line) for line in lines} == {rows * 2 + 5}
    assert all(c.isspace() or 0x2801 <= ord(c) <= 0x28FF for c in particles.plain)
    assert particles.spans
    for span in particles.spans:
        assert span.style.bgcolor is None
        red, green, blue = span.style.color.get_truecolor()
        assert red == green == blue


def test_particle_motion_is_deterministic_and_stops_when_muted():
    first = render_particles(now=0.0, rows=13)
    later = render_particles(now=1.0, rows=13)
    assert first.plain != later.plain
    assert first == render_particles(now=0.0, rows=13)
    assert render_particles(now=0, rows=13, muted=True) == render_particles(
        now=2, rows=13, muted=True
    )


def test_audio_and_thinking_change_particle_motion_even_with_mic_muted():
    quiet = render_particles(now=0.7, rows=13, state="speaking", muted=True)
    loud = render_particles(now=0.7, rows=13, state="speaking", muted=True, output_level=1.0)
    assert quiet.plain != loud.plain
    assert render_particles(now=0.7, rows=13, state="listening", input_level=1).plain != (
        render_particles(now=0.7, rows=13, state="listening").plain
    )
    assert render_particles(now=0.7, rows=13, state="thinking").plain != quiet.plain


def test_context_only_adds_interior_points_and_zero_is_unchanged():
    from eurus.presentation.console.particles import interior

    base = render_particles(now=1.0, rows=13)
    assert render_particles(now=1.0, rows=13, context=0.0) == base
    assert render_particles(now=1.0, rows=13, context=1.0) != base
    assert interior(10) == interior(40)[:10]  # raising the fraction never moves earlier points
    assert all(x * x + y * y + z * z < 1 for x, y, z in interior(200))


def test_view_eases_the_context_fraction_between_redraws():
    from eurus.application.state import ConversationState
    from eurus.presentation.console.view import ConsoleView

    model = ConversationState(context_window=100, context_tokens=100)
    view = ConsoleView(model)
    view.render()
    assert 0 < view.context_shown < 0.2
    for _ in range(5):
        view.render()
    assert view.context_shown < 0.5
    model.clear_conversation()
    before = view.context_shown
    view.render()
    assert 0 < view.context_shown < before
