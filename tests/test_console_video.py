"""The README's demo video: the stretches kept, in order, and the GIF it plays."""

from pathlib import Path

from scripts.generate.console_video import Cut, gif_filter, trim_filter

ROOT = Path(__file__).resolve().parent.parent


def recorded() -> list[Cut]:
    """As the recording writes them: the planner's four, the engineer's, the planner's draft."""
    planner, engineer = "raw/planner.webm", "raw/engineer.webm"
    return [
        *(Cut(video=planner, keep=[float(n), n + 0.5]) for n in range(4)),
        Cut(video=engineer, keep=[30.0, 40.0]),
        Cut(video=engineer, keep=[60.0, 61.8]),
        Cut(video=engineer, keep=[200.0, 208.0]),  # the findings
        Cut(video=engineer, keep=[210.0, 216.0]),  # the evidence
        Cut(video=planner, keep=[300.0, 308.0]),
    ]


def test_each_stretch_is_kept_in_order_from_its_own_recording() -> None:
    cuts = recorded()
    inputs = ["raw/planner.webm", "raw/engineer.webm"]
    chain = trim_filter(cuts, inputs)
    assert chain.count("trim=") == len(cuts)
    assert chain.startswith("[0:v]trim=start=0.000:end=0.500")
    assert "[1:v]trim=start=200.000:end=208.000" in chain
    assert chain.endswith(f"concat=n={len(cuts)}:v=1:a=0[out]")


def test_the_readme_plays_one_palette_gif_at_eight_frames_a_second() -> None:
    made = gif_filter()
    assert made.startswith("fps=8,") and "palettegen" in made and "paletteuse" in made


def test_the_readme_links_its_cover_to_the_video() -> None:
    readme = (ROOT / "README.md").read_text()
    # GitHub plays a GIF inline, not an MP4 kept in the repository.
    assert "(docs/assets/demo-video.gif)](docs/assets/demo-video.mp4)" in readme
    assert readme.index("demo-video.gif") < readme.index("readme/console.png")
