<img src="assets/photosift-icon.png" alt="" width="96">

# PhotoSift

PhotoSift helps you sort large photo folders on your computer.

[![Build](https://github.com/joyboy147/PhotoSift/actions/workflows/release.yml/badge.svg)](https://github.com/joyboy147/PhotoSift/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-black.svg)](LICENSE)

## Download and run

Download the [Windows or Linux release](https://github.com/joyboy147/PhotoSift/releases),
extract it, and open `PhotoSift.exe` on Windows or `PhotoSift` on Linux.
The release includes the models and runs on a CPU. For a source install, see the
[developer guide](docs/development.md#run-from-source).

## Quick start

1. **People.** Choose a reference folder, click **Find people**, then protect
   the groups you recognize. Use **Select all** after checking the groups if
   you want to protect them together.
2. **Review.** Click **Add folder**, then **Analyze photos**. Check the
   classifications and mark any changes. Use the visual-type filter and
   **Select visible batch** to review similar items together.
3. **Organize.** Start with **Copy** to sort files into `safe`, `review`, and
   `delete` folders while keeping your originals.

![PhotoSift Review tab with synthetic example rows](docs/screenshots/review.png)

## What happens to your photos

- Analysis runs locally. Photo paths, face data, and decisions are stored in a
  local database.
- Uncertain images go to **Review**. A missed face alone never puts a photo in
  **Deletion**.
- **Deletion** is PhotoSift’s classification. **Delete** records your decision.
  The `delete` folder is a sorting bucket.
- Moving files to the **Recycle Bin** requires a fresh safety check and typed
  confirmation. PhotoSift rechecks files and protects the last copy in an exact
  duplicate group during deletion.

## More help

- [Desktop options, shortcuts, and CLI examples](docs/usage.md)
- [Text and document classification](docs/content-classification.md)
- [Optional CUDA setup](docs/optional-cuda.md) and
  [large-library performance testing](docs/performance-validation.md)

## Contributing

Browse the [open issues](https://github.com/joyboy147/PhotoSift/issues) or read the
[developer guide](docs/development.md) for setup, tests, and release builds.
Report privacy or security issues through [SECURITY.md](SECURITY.md).

PhotoSift is [MIT licensed](LICENSE). Bundled models and other dependencies have
their own [third-party notices](THIRD_PARTY_NOTICES.md).
