"""Convert a Hinglish Whisper model so the assistant can use it.

Only worth doing on a laptop with 16 GB RAM or a GPU. The Hinglish models
named in the plan are Whisper "medium" or "large" and are too heavy for 8 GB.

    python -m pip install transformers
    python scripts/convert_hinglish_model.py                      # Shunya Labs (medium)
    python scripts/convert_hinglish_model.py Trelis/whisper-hinglish-preview

The converted model is saved in models/whisper-hinglish. The assistant uses
it automatically at the next start. Delete that folder to go back to the
normal Whisper model.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from assistant import hardware  # noqa: E402
from assistant.audio import models  # noqa: E402

DEFAULT_MODEL = "shunyalabs/zero-stt-hinglish"


def main() -> int:
    source = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_MODEL
    hw = hardware.detect()
    if hw.ram_gb < 15 and not hw.cuda:
        print(f"This laptop has {hw.ram_gb} GB RAM and no NVIDIA GPU. The Hinglish models "
              "are too heavy for it.\nThe assistant keeps using Whisper small. Add --force "
              "to convert anyway.")
        if "--force" not in sys.argv:
            return 1
    target = models.hinglish_dir()
    quantization = "float16" if hw.cuda else "int8"
    print(f"Converting {source} to {target} ({quantization}). This downloads a few GB.")
    command = [
        sys.executable, "-m", "ctranslate2.converters.transformers",
        "--model", source, "--output_dir", str(target),
        "--copy_files", "tokenizer.json", "preprocessor_config.json",
        "--quantization", quantization, "--force",
    ]
    result = subprocess.run(command)
    if result.returncode != 0:
        print("The conversion failed. Check that the model name is right and that "
              "'transformers' is installed.")
        return result.returncode
    print("Done. Restart the assistant to use the Hinglish model.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
