import zipfile,xml.etree.ElementTree as ET,json,sys
src=sys.argv[1] if len(sys.argv)>1 else 'Bandaoke Waitlist migration copy.xlsm'
ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(src) as z:
 root=ET.fromstring(z.read('xl/sharedStrings.xml'))
 shared=[''.join(n.text or '' for n in si.findall('.//m:t',ns)) for si in root]
 root=ET.fromstring(z.read('xl/worksheets/sheet3.xml'))
 songs=[]
 for row in root.findall('.//m:sheetData/m:row',ns):
  for cell in row.findall('m:c',ns):
   if not cell.attrib.get('r','').startswith('C'):continue
   if int(row.get('r','0'))<2:continue
   v=cell.find('m:v',ns)
   if v is None:continue
   val=shared[int(v.text)] if cell.get('t')=='s' else v.text
   if val and val.strip():songs.append(val.strip())
 songs=list(dict.fromkeys(songs))
 with open('songs.json','w',encoding='utf8') as f:json.dump(songs,f,ensure_ascii=False,indent=2)
 print('Imported',len(songs),'songs')
