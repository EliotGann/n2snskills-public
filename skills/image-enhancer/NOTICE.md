# Notice

This skill is adapted from the `image-enhancer` skill in
[TheArchitectit/awesome-opencode-skills](https://github.com/TheArchitectit/awesome-opencode-skills/tree/master/image-enhancer),
which is licensed under the Apache License 2.0 (see `LICENSE.txt`).

## Changes from the upstream skill

- Rewritten `SKILL.md`: the upstream file only describes what to do and tells the
  user to `pip install pillow opencv-python`; this version documents real commands.
- Added `scripts/image-enhance` (a wrapper that runs in a pinned `pixi exec`
  environment: python 3.13, pillow 13.0.0, opencv 5.0.0 from conda-forge, no
  pip) and
  `scripts/enhance.py` (analyse, enhance and compare).
- Never renames or overwrites the original; no `-original` copy is made.
- Optional AI upscaling through OpenCV `dnn_superres`, with checksum-verified
  downloads, instead of an unspecified "waifu2x or similar".
- Stated limits (no recovery of missing detail, AI can invent detail).

## Third-party models (downloaded on first use, not redistributed here)

| Model | Implementation (pinned commit) | Licence |
| --- | --- | --- |
| FSRCNN | [Saafke/FSRCNN_Tensorflow](https://github.com/Saafke/FSRCNN_Tensorflow) `6a4812c` | Apache-2.0 |
| ESPCN | [fannymonori/TF-ESPCN](https://github.com/fannymonori/TF-ESPCN) `5c628ec` | Apache-2.0 |
| EDSR | [Saafke/EDSR_Tensorflow](https://github.com/Saafke/EDSR_Tensorflow) `06c7bd6` | Apache-2.0 |
| LapSRN | [fannymonori/TF-LapSRN](https://github.com/fannymonori/TF-LapSRN) `fc51c90` | Apache-2.0 |

Licences as reported by GitHub for each repository when this skill was written;
check the repository if you redistribute the model files.
