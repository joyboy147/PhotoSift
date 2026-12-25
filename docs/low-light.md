# Low-light handling

## Rules

1. A confident protected-person match is still **Important**.
2. Otherwise, a low-light or backlit image is **Review**, never a content-based
   Deletion classification.
3. Byte-identical duplicates are still suggested, with one copy retained.
4. If lighting cannot be measured, the image is **Review**.

## Thresholds

Luma is 0-255, measured on a copy at most 256 px on its longest edge.

| Setting | Value |
| --- | --- |
| Low light | median luma <= 60 |
| Backlit | not low light, >= 30% of pixels <= 60 and >= 25% >= 220 |
| Second detection pass | low light only |
| Second-pass face confidence | 0.85 (normal pass defaults to 0.875) |
| Brightening | gamma towards median 0.45, no lower than 0.35 |

Embeddings are computed from the original pixels, not the brightened copy.

## Measurements

Two public-domain portraits (NASA astronaut, Grace Hopper) and 24 face-free
scikit-image samples, synthetically darkened (gamma 1.6 and six exposure
levels), with noise (sigma 0, 3, 7) at four sizes (640 to 96 px).
Only samples classed as low light are counted. These are historical figures.
The exact source versions and model hashes for that run were not recorded, so
the numbers should not be treated as a reproducible baseline for the current
0.875 default.

| | Missed faces | Images with false faces |
| --- | --- | --- |
| Normal pass only | 92 / 132 | 0 / 1536 |
| With low-light pass | 48 / 132 | 0 / 1536 |

Reproduce with `scripts/evaluate_low_light.py --faces DIR --no-faces DIR`.

## Limits

- Two identities and synthetic darkness are not real night photography. Motion
  blur, coloured lamps, glare and diverse skin tones are not represented.
  Validate with consented night photos before relying on these numbers.
- Backlit images get the Review safeguard but no second detection pass, and
  recall for them was not measured.
- Dark-mode screenshots and dark memes are also kept in Review, so fewer of them
  are suggested for deletion.
- The face settings changed, so cached detections are invalidated. **Re-enrol
  and reconfirm protected people once after upgrading.**
