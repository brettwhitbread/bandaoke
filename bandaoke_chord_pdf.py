"""PDF chord extractor: character-position OCR recovers spaced chord letters.
Requires PyMuPDF and Tesseract. Output is untimed and requires PDF review.
"""
import re, subprocess, tempfile, os, shutil
from pathlib import Path
import fitz
CHORD=re.compile(r'^[A-G](?:#|b)?(?:m|maj|min|dim|aug|sus|add|M|°|ø)?(?:2|4|5|6|7|9|11|13)?(?:sus[24]|add(?:2|4|9|11|13))?(?:/[A-G](?:#|b)?)?$',re.I)
SECTION=re.compile(r'^\s*\[(Intro|Verse|Chorus|Bridge|Solo|Outro|Pre-Chorus|Instrumental|Interlude)(?:[^]]*)\]',re.I)

def _tesseract_executable():
 """Prefer a portable copy shipped with Bandaoke; never depend on working directory."""
 root=Path(__file__).resolve().parent
 portable=root/'tools'/'tesseract'/'5.5.3'/'tesseract.exe'
 if portable.is_file():
  return str(portable)
 legacy=root/'tools'/'tesseract'/'tesseract.exe'
 if legacy.is_file():return str(legacy)
 configured=os.environ.get('BANDAOKE_TESSERACT_EXE','').strip().strip('"')
 if configured and Path(configured).is_file():
  return configured
 installed=Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Tesseract-OCR'/'tesseract.exe'
 if installed.is_file():
  return str(installed)
 found=shutil.which('tesseract')
 if found:return found
 raise RuntimeError('Tesseract OCR is missing. Put the complete Windows Tesseract-OCR folder (EXE, DLLs and tessdata/eng.traineddata) in Bandaoke/tools/tesseract/.')

def _deduplicate_glyphs(glyphs):
 """Remove duplicate makebox detections of the same printed glyph."""
 result=[]
 for glyph in sorted(glyphs,key=lambda z:(z['x'],z['y'])):
  duplicate=None
  for i,old in enumerate(result):
   if old['c'].upper()!=glyph['c'].upper():continue
   overlap_x=max(0,min(old['right'],glyph['right'])-max(old['x'],glyph['x']))
   overlap_y=max(0,min(old['bot'],glyph['bot'])-max(old['y'],glyph['y']))
   if overlap_x/max(.01,min(old['right']-old['x'],glyph['right']-glyph['x']))>.35 and overlap_y/max(.01,min(old['bot']-old['y'],glyph['bot']-glyph['y']))>.35:
    duplicate=i;break
  if duplicate is None:result.append(glyph)
  elif glyph['c'].isupper() and not result[duplicate]['c'].isupper():result[duplicate]=glyph
 return sorted(result,key=lambda z:z['x'])

def extract_pdf(raw):
 if len(raw)>20*1024*1024 or not raw.startswith(b'%PDF-'): raise ValueError('Expected PDF under 20 MB')
 tesseract_exe=_tesseract_executable()
 doc=fitz.open(stream=raw,filetype='pdf')
 if len(doc)>30: raise ValueError('PDF exceeds 30 pages')
 events=[];rows=[];current='Unlabelled';occ={};count=0;warnings=[];active_section=None;section_counts={}
 for page_no,page in enumerate(doc,1):
  scale=3.5;pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
  with tempfile.TemporaryDirectory() as d:
   path=str(Path(d)/'page.png');pix.save(path)
   run=subprocess.run([tesseract_exe,path,'stdout','--psm','6','makebox'],capture_output=True,text=True,timeout=90,env={**os.environ,'TESSDATA_PREFIX':str(Path(tesseract_exe).parent/'tessdata')} if (Path(tesseract_exe).parent/'tessdata'/'eng.traineddata').is_file() else None)
   if run.returncode: raise RuntimeError('Tesseract failed: '+run.stderr[-300:])
  chars=[]
  for ln in run.stdout.splitlines():
   parts=ln.split()
   if len(parts)<6:continue
   try:
    c,x0,y0,x1,y1=parts[0],*map(int,parts[1:5])
   except ValueError:continue
   if len(c)!=1:continue
   chars.append(dict(c=c,x=x0/scale,y=(pix.height-y1)/scale,right=x1/scale,bot=(pix.height-y0)/scale))
  # A second sparse-text OCR pass can recover isolated one-letter chords
  # (especially C) which the uniform-block pass sometimes omits.
  # Only admit a new token if it lies on an already recognized chord row,
  # outside selectable PDF text and does not overlap an existing OCR box.
  sparse=[]
  with tempfile.TemporaryDirectory() as d:
   path=str(Path(d)/'page.png');pix.save(path)
   second=subprocess.run([tesseract_exe,path,'stdout','--psm','11','makebox'],capture_output=True,text=True,timeout=90,env={**os.environ,'TESSDATA_PREFIX':str(Path(tesseract_exe).parent/'tessdata')} if (Path(tesseract_exe).parent/'tessdata'/'eng.traineddata').is_file() else None)
  if second.returncode==0:
   for ln in second.stdout.splitlines():
    parts=ln.split()
    if len(parts)<6:continue
    try:c,x0,y0,x1,y1=parts[0],*map(int,parts[1:5])
    except ValueError:continue
    if len(c)!=1:continue
    sparse.append(dict(c=c,x=x0/scale,y=(pix.height-y1)/scale,right=x1/scale,bot=(pix.height-y0)/scale))
  # Third independent OCR pass: automatic page segmentation. This can detect
  # isolated C glyphs missed by both uniform-block and sparse-text modes.
  # Candidates are accepted only on an existing chord row, outside PDF text,
  # and only when they do not overlap an existing recognized character.
  third=[]
  with tempfile.TemporaryDirectory() as d:
   path=str(Path(d)/'page.png');pix.save(path)
   extra=subprocess.run([tesseract_exe,path,'stdout','--psm','3','makebox'],capture_output=True,text=True,timeout=90,env={**os.environ,'TESSDATA_PREFIX':str(Path(tesseract_exe).parent/'tessdata')} if (Path(tesseract_exe).parent/'tessdata'/'eng.traineddata').is_file() else None)
  if extra.returncode==0:
   for ln in extra.stdout.splitlines():
    parts=ln.split()
    if len(parts)<6:continue
    try:c,x0,y0,x1,y1=parts[0],*map(int,parts[1:5])
    except ValueError:continue
    if len(c)!=1:continue
    third.append(dict(c=c,x=x0/scale,y=(pix.height-y1)/scale,right=x1/scale,bot=(pix.height-y0)/scale))
  textlines=[];headings=[]
  for b in page.get_text('dict')['blocks']:
   for l in b.get('lines',[]):
    t=''.join(s.get('text','') for s in l.get('spans',[])).strip()
    if not t:continue
    textlines.append((l['bbox'],t))
    if SECTION.match(t):headings.append((l['bbox'][1],t.strip('[] ')))
  headings.sort()
  # Group OCR characters into horizontal lines by vertical centers.
  lines=[]
  for c in sorted(chars,key=lambda z:(z['y'],z['x'])):
   center=(c['y']+c['bot'])/2
   best=min(lines,key=lambda r:abs(r['center']-center),default=None)
   if best is None or abs(best['center']-center)>3.8:lines.append({'center':center,'chars':[c]})
   else:best['chars'].append(c)
  for line in sorted(lines,key=lambda r:r['center']):
   letters=_deduplicate_glyphs(line['chars']);y=line['center']
   # Tokenize using actual spatial gaps, rather than OCR's merged word strings.
   tokens=[];group=[]
   for c in letters:
    if group and c['x']-group[-1]['right']>3.5:
     tokens.append(group);group=[]
    group.append(c)
   if group:tokens.append(group)
   candidates=[]
   for tok in tokens:
    word=''.join(z['c'] for z in tok).replace('♯','#').replace('♭','b')
    if len(word)==1 and word.upper() in 'ABCDEFG':word=word.upper()
    x=tok[0]['x'];right=tok[-1]['right']
    if not CHORD.fullmatch(word):continue
    # Reject selectable PDF text (lyrics, section labels, titles).
    if any(b[0]-1<=x and right<=b[2]+1 and b[1]-2<=y<=b[3]+2 for b,_ in textlines):continue
    candidates.append((word,x,right))
   # Fourth pass: re-read each chord-bearing line as a single high-resolution
   # text line (PSM 7). Unlike full-page segmentation, this isolates short C
   # glyphs from nearby lyrics and headings. Accept only standalone C tokens
   # with a location not already occupied by a recognized character.
   if candidates:
    from io import BytesIO
    # The line centre is in PDF points. Crop tightly around the glyph height.
    # Keep the horizontal span of the original chord lane, not the lyric line.
    clip=fitz.Rect(max(0,min(v['x'] for v in letters)-5),max(0,y-7),
                   min(page.rect.width,max(v['right'] for v in letters)+5),
                   min(page.rect.height,y+7))
    if clip.width>15 and clip.height>5:
     with tempfile.TemporaryDirectory() as d:
      crop_path=str(Path(d)/'chordline.png')
      crop_scale=6.0
      page.get_pixmap(matrix=fitz.Matrix(crop_scale,crop_scale),clip=clip,alpha=False).save(crop_path)
      fourth=subprocess.run([tesseract_exe,crop_path,'stdout','--psm','7','tsv'],
       capture_output=True,text=True,timeout=30,
       env={**os.environ,'TESSDATA_PREFIX':str(Path(tesseract_exe).parent/'tessdata')}
       if (Path(tesseract_exe).parent/'tessdata'/'eng.traineddata').is_file() else None)
     if fourth.returncode==0:
      for item in fourth.stdout.splitlines()[1:]:
       fields=item.split('\t',11)
       if len(fields)<12 or fields[11].strip()!='C' or fields[0]!='5':continue
       try:
        sx=clip.x0+float(fields[6])/crop_scale
        sr=sx+float(fields[8])/crop_scale
        cy=clip.y0+(float(fields[7])+float(fields[9])/2)/crop_scale
        confidence=float(fields[10])
       except ValueError:continue
       if confidence<45 or abs(cy-y)>4:continue
       if any(sx<right+1.8 and sr>x-1.8 for _,x,right in candidates):continue
       if any(sx<z['right']+1 and sr>z['x']-1 for z in letters):continue
       if any(b[0]-1<=sx and sr<=b[2]+1 and b[1]-2<=cy<=b[3]+2 for b,_ in textlines):continue
       candidates.append(('C',sx,sr))
    candidates.sort(key=lambda item:item[1])
    # Cross-check all single-letter chord glyphs against the independent
    # sparse/automatic passes, not just C.  Dense chord rows can be read by
    # PSM 6 as G+O+D (an invalid token) even when PSM 11 sees G and D.
    # Only supplement rows with an already verified chord and reject glyphs
    # overlapping a recognised chord or selectable PDF text.
    if candidates:
     for sc in [*sparse,*third]:
      letter=sc['c'].upper()
      if letter not in 'ABCDEFG' or abs((sc['y']+sc['bot'])/2-y)>2.7:continue
      sx,sr=sc['x'],sc['right']
      if any(sx<right+1.8 and sr>x-1.8 for _,x,right in candidates):continue
      if any(b[0]-1<=sx and sr<=b[2]+1 and b[1]-2<=y<=b[3]+2 for b,_ in textlines):continue
      # Repeated OCR modes may produce the same letter with slightly
      # different boxes. Never add a duplicate at the same location.
      candidates.append((letter,sx,sr))
     candidates.sort(key=lambda item:item[1])
   if not candidates:continue
   # Skip header/tuning area on first page. Later pages may start mid-section.
   if page_no==1 and headings and y<headings[0][0]:continue
   # Identify section by heading occurrence, not its repeated title.
   prior=[(hy,n) for hy,n in headings if hy<=y]
   if prior:
    hy,heading_text=prior[-1]
    heading_key=(page_no,round(hy,2))
    if heading_key not in occ:
     base=heading_text.strip()
     match=re.match(r'^(.*?)(?:\s+(\d+))?$',base)
     kind=match.group(1).strip() if match else base
     explicit=match.group(2) if match else None
     section_counts[kind.lower()]=max(section_counts.get(kind.lower(),0)+1,int(explicit) if explicit else 0)
     occ[heading_key]={'id':f'section-{page_no}-{len(occ)+1}','label':f'{kind} {explicit or section_counts[kind.lower()]}' }
    active_section=occ[heading_key]
   elif active_section is None:
    active_section={'id':'section-unlabelled','label':'Unlabelled'}
   section_name=active_section['label']
   section_id=active_section['id']
   row_id=f'p{page_no}-r{sum(r["page"]==page_no for r in rows)+1}'
   lyric_candidates=[(b[1],txt) for b,txt in textlines if 0<=b[1]-y<=34 and not SECTION.match(txt)]
   lyric=min(lyric_candidates,key=lambda x:x[0])[1] if lyric_candidates else ''
   for word,x,right in candidates:
    count+=1;events.append({'id':f'pdf-{count}','chord':word,'time':None,'source':'pdf_ocr_chars','page':page_no,'row_id':row_id,'x':round((x+right)/2,2),'y':round(y,2),'section':section_name,'section_id':section_id,'confidence':None})
   rows.append({'id':row_id,'page':page_no,'section':section_name,'section_name':section_name,'section_id':section_id,'chords':[v[0] for v in candidates],'lyric':lyric,'count':len(candidates)})
  if not any(r['page']==page_no for r in rows):warnings.append(f'Page {page_no} produced no chord rows; inspect original PDF')
 # Ensure each named section heading has chord coverage or explicitly warn.
 for page_no,page in enumerate(doc,1):
  for t in page.get_text().splitlines():
   m=SECTION.match(t)
   if m and not any(r['page']==page_no and r['section'].lower().startswith(m.group(1).lower()) for r in rows):warnings.append(f'Check {t} on page {page_no}: no chords recognized under heading')
 warnings.append('Four OCR passes (including targeted high-resolution chord rows) completed; individual chords may still require PDF review.')
 warnings.append('Character OCR may still omit or misread chords; compare every row and section against the original PDF before timing.')
 return {'format':'bandaoke-chord-extraction-v2','engine':'pymupdf+tesseract-character-boxes-psm6-11-3-plus-row7','count':len(events),'pages':len(doc),'events':events,'rows':rows,'warnings':warnings}
