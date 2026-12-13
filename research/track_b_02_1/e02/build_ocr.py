"""Build only the optional Windows OCR utility, without reading any CV."""
import os
import subprocess
from pathlib import Path
import sys

windows = Path(os.environ["SystemRoot"])
dest = Path(sys.argv[1]).resolve()
meta = Path(os.environ["ProgramFiles(x86)"])/"Windows Kits/10/UnionMetadata"
gac = windows/"Microsoft.NET/assembly"
refs = [next(gac.rglob(name+".dll")) for name in
        ("System.Runtime.WindowsRuntime","System.Runtime","System.Runtime.InteropServices.WindowsRuntime")]
refs.append(sorted(meta.glob("10.*/Windows.winmd"))[-1])
subprocess.run([str(windows/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"),
                "/nologo", "/out:"+str(dest/"LocalOcr.exe"),
                *["/reference:"+str(p) for p in refs],
                str(Path(__file__).with_name("LocalOcr.cs"))], check=True)
