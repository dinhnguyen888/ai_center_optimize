"""Disposable mobile PaddleOCR/ONNX process for bounded printed-text extraction.

OCR detection finds boxes and recognition decodes their characters. ONNX Runtime
runs fixed exported neural graphs on CPU. PDF rasterization renders one page at a
time; limited upsampling can recover small diacritics without changing source
content. Confidence is not a correctness guarantee. This module never calls an LLM
(large language model) or grants permissions; its parent has already checked ownership.


Optical character recognition (OCR) extracts printed text from page images.
ONNX (Open Neural Network Exchange) is the exported neural-graph format used by the local CPU runtime.
"""
import argparse
import json
import math
from pathlib import Path
import resource
import numpy as np
from PIL import Image
import pypdfium2 as pdfium


def geometry(width,height,args):
    """Validate positive raster geometry before allocating OCR working buffers.

    width/height are proposed pixels and args supplies trusted dimension/pixel
    ceilings. Returns None or raises ValueError, which the parent reports as a
    sanitized extraction failure. No model or file IO occurs here; the detector
    separately caps its neural input side to bound graph scratch memory."""
    if min(width,height)<=0 or max(width,height)>args.max_dimension or width*height>args.max_pixels:
        raise ValueError('raster limit')


def make_pipeline(manifest,profile):
    """Load a pinned CPU detector/recognizer profile with two inference threads and a bounded detector raster.

    profile selects en, latin or vi server-owned weights. Vietnamese uses matching
    229-character classes and a fixed 48x320 recognizer input; no dictionary is
    attached to unrelated stock weights. Pipeline creation may allocate model
    memory; this process exits after the job and never keeps models resident.
    """
    from paddleocr import PaddleOCR
    value=manifest['profiles'][profile]
    options={'text_rec_input_shape':[3,48,320]} if profile=='vi' else {}
    return PaddleOCR(text_detection_model_name=manifest['detector'],text_recognition_model_name=value['recognizer'],
                     text_detection_model_dir=manifest['detector_dir'],text_recognition_model_dir=value['recognizer_dir'],
                     use_doc_orientation_classify=False,use_doc_unwarping=False,use_textline_orientation=False,
                     text_det_limit_side_len=1280,text_det_limit_type='max',
                     device='cpu',engine='onnxruntime',engine_config={'providers':['CPUExecutionProvider'],'intra_op_num_threads':2,'inter_op_num_threads':1},**options)


def predict_page(pipelines,manifest,image,number,args):
    """Extract a page with explicit language or a documented automatic script heuristic.

    Inputs are local pinned pipelines/manifest, validated PIL page and page index.
    Returns original-coordinate boxes, exact decoded text, scores and warnings.
    Auto first uses Latin; visible accents trigger the Vietnamese recognizer. For
    mixed pages, accented lines use Vietnamese output while ASCII lines retain
    Latin output. Explicit vi/en avoids heuristic ambiguity. No spelling correction
    or substitution of expected ground truth is performed. Empty text warns.
    """
    width,height=image.size;geometry(width,height,args)
    scale=min(2.,math.sqrt(args.max_pixels/(width*height)),args.max_dimension/max(width,height)) if min(width,height)<800 else 1.
    if scale>1:image=image.resize((int(width*scale),int(height*scale)),Image.Resampling.LANCZOS)
    array=np.asarray(image.convert('RGB'))
    profile=args.language if args.language!='auto' else 'latin'
    if profile not in pipelines:pipelines[profile]=make_pipeline(manifest,profile)
    values=list(pipelines[profile].predict(array))
    result=values[0].json['res'] if values else {}
    texts=result.get('rec_texts',[]);raw_scores=result.get('rec_scores',[])
    if args.language=='auto' and any(any(ord(c)>127 and c.isalpha() for c in text) for text in texts):
        if 'vi' not in pipelines:pipelines['vi']=make_pipeline(manifest,'vi')
        other=list(pipelines['vi'].predict(array))
        replacement=other[0].json['res'] if other else {}
        candidate=replacement.get('rec_texts',[])
        if len(candidate)==len(texts) and replacement.get('rec_boxes')==result.get('rec_boxes'):
            for index,text in enumerate(texts):
                if any(ord(c)>127 and c.isalpha() for c in text+candidate[index]):
                    texts[index]=candidate[index];raw_scores[index]=replacement['rec_scores'][index]
        elif candidate:
            result=replacement;texts=candidate;raw_scores=replacement.get('rec_scores',[])
    scores=[float(v) if math.isfinite(float(v)) else 0. for v in raw_scores]
    boxes=[[float(v)/scale for v in box] for box in result.get('rec_boxes',[])]
    warning='unreadable_page' if not texts else 'low_confidence' if any(v<.85 for v in scores) else None
    return dict(page_number=number,image_width=width,image_height=height,coordinate_space='page_pixels',extracted_text=('\n'.join(texts)+'\n') if texts else '',text_boxes=boxes,
                recognition_scores=scores,page_status='warning' if warning else 'succeeded',warning_code=warning)


def main():
    """Run bounded pages sequentially and write private JSON for the parent process.

    CLI inputs are server-selected paths/limits. Model files are local/hash-verified
    by the parent; no runtime download is required. Pages and temporary rasters are
    released between predictions. Output contains content only in the private result
    file, never logs. Parent kills this process group at its shared job deadline.
    """
    parser=argparse.ArgumentParser()
    for name in ('manifest','input','output'):parser.add_argument('--'+name,type=Path,required=True)
    for name in ('max-pages','max-pixels','max-dimension'):parser.add_argument('--'+name,type=int,required=True)
    parser.add_argument('--language',choices=['auto','en','vi'],default='auto')
    args=parser.parse_args();manifest=json.loads(args.manifest.read_text())
    pipelines={}
    pages=[]
    if args.input.read_bytes()[:5]==b'%PDF-':
        document=pdfium.PdfDocument(str(args.input))
        try:
            if not 0<len(document)<=args.max_pages:raise ValueError('page limit')
            for index in range(len(document)):
                page=document[index]
                try:
                    width,height=page.get_size();scale=min(3.,args.max_dimension/max(width,height),math.sqrt(args.max_pixels/(width*height)))
                    geometry(int(width*scale),int(height*scale),args)
                    bitmap=page.render(scale=scale)
                    try:
                        image=bitmap.to_pil()
                        try:pages.append(predict_page(pipelines,manifest,image,index+1,args))
                        finally:image.close()
                    finally:bitmap.close()
                finally:page.close()
        finally:document.close()
    else:
        with Image.open(args.input) as image:pages.append(predict_page(pipelines,manifest,image,1,args))
    args.output.write_text(json.dumps({'pages':pages,'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},ensure_ascii=False)+'\n')
    args.output.chmod(0o600)


if __name__=='__main__':main()
