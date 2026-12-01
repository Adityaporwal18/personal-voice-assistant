"""Draw the app icons (icon-192.png and icon-512.png) for the home screen.

Run once:  python scripts/make_icons.py
The PNG files are kept in git, so this only needs to run if the look changes.
"""

from pathlib import Path

import cv2
import numpy as np

WEB = Path(__file__).resolve().parent.parent / "assistant" / "web"
BACKGROUND = (16, 11, 7)        # BGR for #070b10
ACCENT = (255, 227, 79)         # BGR for #4fe3ff


def draw(size: int) -> np.ndarray:
    scale = 4                    # draw large, then shrink, for smooth edges
    big = size * scale
    image = np.zeros((big, big, 3), dtype=np.float32)
    image[:] = BACKGROUND
    centre = (big // 2, big // 2)

    # The glowing core: bright in the middle, fading out.
    yy, xx = np.mgrid[0:big, 0:big]
    distance = np.hypot(xx - centre[0] + big * 0.03, yy - centre[1] + big * 0.04) / (big * 0.21)
    glow = np.clip(1.0 - distance, 0, 1) ** 1.4
    white = np.clip(1.0 - distance * 2.6, 0, 1)
    for channel in range(3):
        image[..., channel] += glow * (ACCENT[channel] - BACKGROUND[channel])
        image[..., channel] += white * (255 - ACCENT[channel])

    ring = np.zeros((big, big, 3), dtype=np.uint8)
    cv2.circle(ring, centre, int(big * 0.385), ACCENT, int(big * 0.008), cv2.LINE_AA)
    image = image * 1.0 + ring.astype(np.float32) * 0.35
    arcs = np.zeros((big, big, 3), dtype=np.uint8)
    radius = int(big * 0.3)
    thick = int(big * 0.02)
    cv2.ellipse(arcs, centre, (radius, radius), 0, -90, -30, ACCENT, thick, cv2.LINE_AA)
    cv2.ellipse(arcs, centre, (radius, radius), 0, 90, 150, ACCENT, thick, cv2.LINE_AA)
    image = np.maximum(image, arcs.astype(np.float32))

    image = np.clip(image, 0, 255).astype(np.uint8)
    return cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)


if __name__ == "__main__":
    for size in (192, 512):
        path = WEB / f"icon-{size}.png"
        cv2.imwrite(str(path), draw(size))
        print("wrote", path)
