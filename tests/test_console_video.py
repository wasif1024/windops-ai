"""The README's demo video: the stretches kept, in order, and its cover (make readme-video)."""

from pathlib import Path

from PIL import Image

from scripts.generate.console_video import Cut, cover, duration, findings_stretch, trim_filter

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


def test_the_cover_is_taken_from_the_agents_findings() -> None:
    cuts = recorded()
    assert findings_stretch(cuts) == 6
    assert abs(duration(cuts, 6) - (2.0 + 10.0 + 1.8)) < 1e-9


def test_the_cover_has_a_play_button(tmp_path: Path) -> None:
    frame, made = tmp_path / "frame.png", tmp_path / "cover.png"
    Image.new("RGB", (1280, 720), (240, 240, 240)).save(frame)
    cover(frame, made)
    picture = Image.open(made).convert("RGB")
    assert picture.size == (1280, 720)
    assert picture.getpixel((640 - 50, 360)) == (255, 255, 255)


def test_the_readme_links_its_cover_to_the_video() -> None:
    readme = (ROOT / "README.md").read_text()
    assert "(docs/assets/demo-video.png)](docs/assets/demo-video.mp4)" in readme
    assert readme.index("demo-video.png") < readme.index("console-tour.png")
