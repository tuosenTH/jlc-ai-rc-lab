"""Public datasheet input, preserving access controls and exact SKU provenance."""
from urllib.parse import urlsplit
import requests
ALT={'C412367':{
 'mpn':'TS3315A',
 'product':'https://www.lcsc.com/product-detail/Tactile-Switches_SHOU-HAN-TS3315A_C412367.html',
 'pdf':'https://datasheet.lcsc.com/datasheet/pdf/1d12b9f1a61faf6fb79419a1750d1c14.pdf?productCode=C412367'}}
HOSTS={'atta.szlcsc.com','atta.lcsc.com','datasheet.lcsc.com','jlc-prod-smt.oss-eu-central-1.aliyuncs.com'}
LIMIT=16*1024*1024
def normalized_product(p):
 v=ALT.get(p.get('code'))
 if not v or str(p.get('mpn')).strip().upper()!=v['mpn']:return p
 return {**p,'pdf_primary':p.get('pdf'),'url':v['product'],'pdf':v['pdf'],'pdf_source':'立创公开同料号手册'}
def fetch_public_pdf(p):
 v=urlsplit(p.get('pdf',''))
 if v.scheme!='https' or v.hostname not in HOSTS or v.port not in (None,443) or v.username or v.password or not v.path.lower().endswith('.pdf'):
  raise ValueError('未找到允许读取的公开 PDF，可选择已下载的同型号手册')
 try:
  with requests.get(p['pdf'],stream=True,allow_redirects=False,timeout=(6,12)) as r:
   if r.status_code in (401,403):raise ValueError('原手册站点拒绝读取（403）。可先打开商品页下载公开手册，再选择本地 PDF；不会把缺失资料当作已核对。')
   if 300<=r.status_code<400:raise ValueError('该手册地址是跳转页；请选择本地 PDF 或同料号公开直链。')
   r.raise_for_status()
   out=bytearray()
   for piece in r.iter_content(65536):
    out.extend(piece)
    if len(out)>LIMIT:raise ValueError('PDF 超过 16 MB')
   if not out.startswith(b'%PDF-'):raise ValueError('资料链接返回的不是 PDF；请选择本地手册。')
   return bytes(out)
 except requests.Timeout as e:raise ValueError('公开手册站点响应超时，请稍后重试或选择本地 PDF。') from e
 except requests.RequestException as e:raise ValueError('未能从公开来源读取手册，可选择本地 PDF。') from e

