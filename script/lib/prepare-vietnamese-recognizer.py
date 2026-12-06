#!/usr/bin/env python3
"""Prepare a Vietnamese PaddleOCR recognizer with its matching character classes.

CTC (connectionist temporal classification) maps neural output indexes to a fixed
character dictionary. Adding characters to stock weights cannot teach missing
classes. This uses already-trained Vietnamese PaddleOCR ONNX weights plus their
matching charset; no training, cloud inference or document upload occurs here.
"""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request
import yaml

REPO='truonggiabao7/ocrdoc-models'
REVISION='9b5346432fb84a447fdc4d780a7741126b446b0f'
ARTIFACTS={'recognition.onnx':('inference.onnx','767305d37d06728fe9578ff8132595ce23f66139df5e2937fd4131bd1dc34f12'),
           'charset.txt':('charset.txt','5d801bf60472c4c1b184b6b6843aa2c754d8daf1429247e07658ee0bd79ab448')}


def prepare(directory):
    """Acquire hash-pinned pretrained OCR weights/charset and a recorded config template.

    directory is private operator-controlled model storage. Returns provenance;
    raises on download/hash/dictionary mismatch, never silently substitutes a
    different model. Only model artifacts are downloaded; no input documents or
    credentials are transmitted. The generated YAML binds the exact class order.
    """
    directory.mkdir(parents=True,exist_ok=True)
    for remote,(name,digest) in ARTIFACTS.items():
        path=directory/name
        if not path.exists():
            with urllib.request.urlopen(f'https://huggingface.co/{REPO}/resolve/{REVISION}/{remote}',timeout=120) as source:path.write_bytes(source.read())
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise ValueError('OCR artifact hash mismatch')
    chars=(directory/'charset.txt').read_text().splitlines()
    if any(c not in chars for c in 'ịỉờệếễự'):raise ValueError('Vietnamese charset incomplete')
    official='PaddlePaddle/PP-OCRv6_medium_rec_onnx'
    url=f'https://huggingface.co/{official}/resolve/50c7eacafc52fa7bcf4194e8cd08e46f8558504b/inference.yml'
    raw=urllib.request.urlopen(url,timeout=30).read()
    if hashlib.sha256(raw).hexdigest()!='991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129':raise ValueError('OCR template hash mismatch')
    config=yaml.safe_load(raw)
    config['PostProcess']['character_dict']=chars
    (directory/'inference.yml').write_text(yaml.safe_dump(config,allow_unicode=True))
    provenance=dict(source=REPO,revision=REVISION,license='Apache-2.0 per author model card',
                    model_card='https://huggingface.co/'+REPO,template_url=url,
                    template_sha256=hashlib.sha256(raw).hexdigest(),trained_by_service=False,
                    onnx_sha256=ARTIFACTS['recognition.onnx'][1],charset_sha256=ARTIFACTS['charset.txt'][1])
    (directory/'provenance.json').write_text(json.dumps(provenance,indent=2)+'\n')
    return provenance


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output-dir',type=Path,required=True)
    prepare(parser.parse_args().output_dir)
