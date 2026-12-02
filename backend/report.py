import textwrap


def build_report(run):
    lines = [
        "RefactAI | Technical debt report", "",
        f"Repository: {run['name']}", f"URL: {run['url']}",
        f"Commit: {run['sha']}", f"Analysis date (UTC): {run['date']}",
        f"First-parent history: {run['window']['commits']} commits",
        f"Window: {run['window']['oldest']} to {run['window']['newest']}",
        f"Scope: {len(run['files'])} Python files analyzed, {len(run['skipped'])} files skipped",
        "Limits: 150 commits, 500 Python files, 256 KiB per file, 75 MiB stored repository.", "",
        f"Scoring: {run['method']} | Overall risk: {run['overall']}/100",
        "Overall risk is the arithmetic mean of file scores.",
        "Low 0-24.9 | Medium 25-49.9 | High 50-74.9 | Critical 75-100.",
        "Bug-fix counts are estimates inferred from commit subjects.", "", "Risk distribution",
    ]
    for label in ("Low", "Medium", "High", "Critical"):
        lines.append(f"{label}: {sum(item['category'] == label for item in run['files'])}")
    lines.extend(["", "Top hotspots and recommendations"])
    for item in run["files"][:10]:
        lines.extend(["", f"{item['path']} | {item['category']} | {item['score']}/100",
                      f"Business importance: {item['importance'] or 'Unrated'}"])
        for driver in item["drivers"][:3]:
            lines.extend([f"{driver['label']}: {driver['value']} (+{driver['points']} points)", driver["advice"]])
    wrapped = [part for line in lines for part in (textwrap.wrap(line, width=88) or [""])]
    pages = [wrapped[start:start + 47] for start in range(0, len(wrapped), 47)]
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"]
    children = []
    for index, page in enumerate(pages, 1):
        number = len(objects) + 1
        children.append(f"{number} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {number + 1} 0 R >>".encode())
        commands = ["BT /F1 10 Tf 14 TL 40 748 Td"]
        for line in [f"RefactAI  |  {index}/{len(pages)}", "", *page]:
            line = line.encode("cp1252", "backslashreplace").decode("cp1252")
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(f"({escaped}) Tj T*")
        stream = "\n".join([*commands, "ET"]).encode("cp1252")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects[1] = f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(children)}] >>".encode()
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)

