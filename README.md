# MinerU 2.5 — MLX CLI

A small command-line wrapper around [MinerU 2.5](https://github.com/opendatalab/MinerU) running on [MLX](https://github.com/ml-explore/mlx). Convert a PDF or image into a single ZIP archive containing Markdown, extracted figures, a JSON content list and layout overlays.

Designed for Apple Silicon (M-series Macs). The model — `mlx-community/MinerU2.5-2509-1.2B-bf16` — is downloaded automatically from Hugging Face on first run.

## Features

- Layout detection + content recognition in a single pass (`two_step_extract`).
- Streams pages one at a time — handles 1000-page books without OOM.
- Renders Markdown with inline figure references (`![](images/page_NNN_block_MM.png)`).
- Drops paratext (headers, footers, page numbers) by default; toggle with a flag.
- Page-range selection with the usual syntax: `"1-50, 60-80, 100"`.

## Requirements

- Apple Silicon Mac (MLX requires an M-series chip).
- Python 3.10 – 3.13.
- Around 2 GB of free disk for the model on first run.

## Install

```bash
git clone <this-repo> mineru-mlx-cli
cd mineru-mlx-cli
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
# Whole document, default settings (image analysis on, paratext stripped)
python3 minerU-cli.py book.pdf

# Choose where the ZIP lands
python3 minerU-cli.py book.pdf -o /tmp/book.zip

# Process a subset of pages
python3 minerU-cli.py book.pdf -p "1-20, 40, 50-55"

# Single image
python3 minerU-cli.py figure.png

# Keep headers / footers / page numbers and skip image analysis
python3 minerU-cli.py book.pdf --keep-paratext --no-image-analysis

# Higher render DPI for small text
python3 minerU-cli.py paper.pdf --dpi 250

# Use a local copy of the model instead of downloading from HF
python3 minerU-cli.py book.pdf --model /path/to/MinerU2.5-2509-1.2B-bf16
```

Run `python3 minerU-cli.py --help` for the full list of options.

## Output ZIP layout

```
<stem>.zip
├── <stem>.md                          # full Markdown with inline figure refs
├── <stem>_content_list.json           # per-page list of typed blocks (bbox, content, ...)
├── pages/                             # source pages as rendered (one PNG per page)
│   ├── page_001.png
│   └── ...
├── layout/                            # same pages with bbox + type overlay
│   ├── page_001.png
│   └── ...
└── images/                            # cropped figures / charts referenced from the Markdown
    ├── page_001_block_03.png
    └── ...
```

Block types in the JSON include `text`, `title`, `list_item`, `table`, `equation`, `image`, `chart`, `image_caption`, `table_caption`, `header`, `footer`, `page_number`, ... See [`mineru-vl-utils` `BlockType`](https://github.com/opendatalab/mineru-vl-utils/blob/main/mineru_vl_utils/structs.py) for the full set.

## Notes

- First run downloads the model (~1.3 GB in bf16) into the standard Hugging Face cache (`~/.cache/huggingface/hub/`).
- Speed on an M-series Mac: roughly 1.5–3 s per page depending on density and SoC.
- LaTeX math is preserved in the Markdown (`\(...\)` inline, `\[...\]` display).
- Image analysis on tables produces HTML tables; on charts and figures it produces a textual description.

## Credits

- Model: [`opendatalab/MinerU2.5-2509-1.2B`](https://huggingface.co/opendatalab/MinerU2.5-2509-1.2B), MLX conversion by [`mlx-community`](https://huggingface.co/mlx-community/MinerU2.5-2509-1.2B-bf16).
- Pipeline: [`mineru-vl-utils`](https://github.com/opendatalab/mineru-vl-utils) (Apache-2.0).
- Inference engine: [`mlx-vlm`](https://github.com/Blaizzy/mlx-vlm) (MIT).
- The MinerU 2.5 model itself is released under AGPL-3.0; check that license before redistributing extractions.
