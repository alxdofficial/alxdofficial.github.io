"""Local preflight for portable figure-first episode inputs. No network or publishing."""
from pathlib import Path
from datetime import date
import argparse, json
from PIL import Image
from synthesize import chunks_for

def validate(path):
    data = json.loads(path.read_text())
    for field in ['title', 'sourceUrl', 'sourceLabel', 'sourceStatus', 'rightsNote', 'firstSubmitted']:
        assert isinstance(data.get(field), str) and data[field].strip(), f'Missing {field}'
    date.fromisoformat(data.get('briefingDate', '2026-10-18'))
    assert isinstance(data.get('segments'), list) and data['segments'], 'No segments'
    counts = []
    for i, s in enumerate(data['segments'], 1):
        assert s.get('spoken_text', '').strip(), f'Section {i}: missing spoken text'
        assert s.get('takeaway', '').strip(), f'Section {i}: missing concise takeaway'
        assert s.get('sectionTitle', '').strip(), f'Section {i}: missing section title'
        fig = s['figure']
        views = fig.get('views') or [{'startText': ''}]
        assert views[0].get('startText') == '', f'Section {i}: first view must start at zero'
        positions = []
        for j, v in enumerate(views):
            anchor = v.get('startText')
            assert isinstance(anchor, str), f'Section {i}: missing startText'
            if j:
                assert anchor and s['spoken_text'].count(anchor) == 1, f'Section {i}: nonunique/empty anchor'
                positions.append(s['spoken_text'].index(anchor))
            f = dict(fig, **v)
            p = Path(f['path'])
            assert p.is_absolute() and p.is_file(), f'Section {i}: image requires readable absolute path: {p}'
            with Image.open(p) as im:
                assert im.width > 0 and im.height > 0
                im.verify()
            assert f.get('label') and f.get('credit'), f'Section {i}: source panel needs label and credit'
            crop = f.get('crop')
            if crop:
                if isinstance(crop, dict):
                    x, y, w, h = [crop[k] for k in ('x', 'y', 'width', 'height')]
                    crop = [x, y, x+w, y+h]
                assert len(crop) == 4 and all(0 <= v <= 1 for v in crop), f'Section {i}: invalid normalized crop'
                assert crop[0] < crop[2] and crop[1] < crop[3], f'Section {i}: empty crop'
        assert positions == sorted(set(positions)), f'Section {i}: view anchors must be unique and ordered'
        chunks = chunks_for(s)
        assert chunks
        counts.append({'section': i, 'words': len(s['spoken_text'].split()), 'phrases': len(chunks), 'views': len(views)})
    return {'input': str(path), 'input_validation': 'passed', 'sections': counts, 'words': sum(c['words'] for c in counts), 'limitation': 'Does not validate scientific claims, source rights, visual legibility, or spoken content.'}

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs', nargs='+', type=Path)
    a = p.parse_args()
    for src in a.inputs:
        print(json.dumps(validate(src), indent=2))
