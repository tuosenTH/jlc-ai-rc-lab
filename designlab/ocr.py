"""Optional, offline Windows OCR with an explicit uncertainty warning in the caller."""
import os
from pathlib import Path
import subprocess
import tempfile


def read_image(raw):
    if os.name!='nt':
        raise ValueError('本机未提供 Windows OCR，可粘贴参数表或提交文字版 PDF。')
    with tempfile.TemporaryDirectory() as d:
        from PIL import Image
        from io import BytesIO
        with Image.open(BytesIO(raw)) as img:
            if img.width*img.height>24_000_000:
                raise ValueError('图片过大，请先裁剪到参数表。')
            img.thumbnail((3200,3200))
            file=Path(d)/'table.png'
            img.convert('RGB').save(file)
        try:
            proc=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',
                                 str(Path(__file__).with_name('ocr.ps1')),str(file)],
                                capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError('本机 OCR 不可用，请粘贴文字版规格。') from None
        result=proc.stdout.decode('utf-8',errors='replace').strip()
        if proc.returncode or not result:
            raise ValueError('图片没有可辨认文字或系统未启用 OCR，请粘贴原文。')
        return result
