#!/usr/bin/env python3
"""변환 결과(layers/*.json + assets/)를 편집기 샘플(ds-editor/samples.js)로 묶는다. 이미지는 data URI로 넣는다.

사용: python3 -I tools/build_samples.py 출력samples.js 이름1=layers1.json[:assets폴더] 이름2=layers2.json ...
  예) python3 -I tools/build_samples.py ds-editor/samples.js "커피 배너(AI)=ai.json" "썸머 배너(PSD)=psd.json:결과폴더"
assets 폴더는 JSON 안의 image 레이어 src(상대경로)가 있는 기준 폴더다.
"""
import base64, json, os, sys

def main():
    out, specs = sys.argv[1], sys.argv[2:]
    samples = []
    for i, sp in enumerate(specs):
        name, rest = sp.split('=', 1)
        jpath, _, base = rest.partition(':')
        d = json.load(open(jpath, encoding='utf8'))
        base = base or os.path.dirname(jpath)
        for l in d['layers']:
            if l.get('kind') == 'image' and l.get('src') and not l['src'].startswith('data:'):
                b = open(os.path.join(base, l['src']), 'rb').read()
                l['src'] = 'data:image/png;base64,' + base64.b64encode(b).decode()
        samples.append({'id': 's%d' % (i + 1), 'name': name, 'w': d['w'], 'h': d['h'], 'layers': d['layers']})
    with open(out, 'w', encoding='utf8') as f:
        f.write('/* 샘플 템플릿: tools/ds_batch.py 변환 결과를 tools/build_samples.py로 묶은 파일 */\nwindow.DS_SAMPLES=' +
                json.dumps(samples, ensure_ascii=False, separators=(',', ':')) + ';\n')
    print('saved', out, [(s['name'], s['w'], s['h'], len(s['layers'])) for s in samples], round(os.path.getsize(out) / 1e6, 2), 'MB')

if __name__ == '__main__':
    main()
