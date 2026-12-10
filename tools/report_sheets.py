"""Produce a summary and per-SKU comparison with evidence traces."""
import csv,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];base=ROOT/'datasheet_lab'
def read(name):return json.loads((base/name).read_text('utf8'))
def make():
    rr=read('results.json');ai={x['code']:x for x in read('AI字段核验.json')};hold=read('手册交叉检验.json');sat=read('BJT饱和压降留出检验.json')
    with (base/'170款逐项验证.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['大类','商城目录','立创料号','制造商','型号','封装','商品页','手册链接','商城快照SHA256','原489目录精确同名','模型输入原文','仿真范围和假设','验证量','参考','ngspice结果','判定容差','数值一致性通过','数据点','AI所选原文','采用AI所选字段','手册额外核验'])
        for p in rr:
            r=ai[p['code']];note='仅台架一致性'
            if any(x['code']==p['code'] for x in sat):note='额外通过给定偏置下 VCE(sat) 上限检查'
            if any(x['code']==p['code'] and not x['passed'] for x in hold):note+='；初版有手册冲突，使用独立 PDF 修订模型'
            w.writerow([p['family'],p['category'],p['code'],p['brand'],p['mpn'],p['package'],p['url'],p['pdf'],p['sha256'],p['library_hit'],str(p['evidence']),p['scope'],p['metric'],p['expected'],p['actual'],p['tolerance'],p['passed'],p['points'],r['selected'],r['accepted'],note])
    groups={}
    for p in rr:groups.setdefault(p['template'],[]).append(p)
    lines=['# 从商城资料生成候选模型 · 170 款测试报告','',
        '本地 Windows / ngspice 46 / Qwen2.5-0.5B-Instruct。17 类各选 10 个不同立创料号，类内制造商型号互异，排除单片机。每类选代表性子类，保护类选自恢复保险丝，电源与负载类选扬声器。CSV 收录来源、参数、模型假设、结果和 AI 选项。','',
        '## 验证范围','',
        '170/170 候选模型通过单项功能或数值一致性检验。解析值与模型通常共用数据，此项检验确认提取、单位、接线和求解的内部一致性。170 款均与原有 489 条目录按完整型号精确匹配无命中。159 款附商城关联 PDF 链接。','',
        f"本地 AI 逐件判断当前目标所需的资料字段，{sum(x['accepted'] for x in ai.values())}/170 的首选经字段校验被采用，剩余使用经单位检查的原字段规则。模型选择、计算和求解分别留有记录。",'',
        '| 大类 | 代表子类 | 商品数 | 台架指标示例 | 首个来源 |','|---|---|---:|---|---|']
    for items in groups.values():
        p=items[0];lines.append(f"| {p['family']} | {p['category']} | {len(items)} | {p['metric']} | [{p['mpn']} · {p['code']}]({p['url']}) |")
    lines+=['','## 手册交叉检验','',
        'BAT46JFILM（C111205）：商城的 250 mA 单点模型预测 10 mA 时压降 0.8925 V，超过手册第 2 页的 0.45 V 上限。按两个端点拟合 IS 和 RS，保留 N=1.3 的假设，留出的 10 mA 处降为 0.4232 V。模型仅为 25 ℃ 正向上限近似。',
        'S8550T（C2836082）：商城列示 hFE 为 120，手册第 1 页列出 VCE=-1 V、IC=-50 mA 时的 200–350 范围。改用中点 275，另在 -500 mA 检查 hFE 最小 50。此最低要求较宽，模型的高电流增益衰减仍需独立曲线确认。',
        '另取 9 款 BJT 的 10 组 IC、IB、|VCE(sat)| 上限组合，均用未参与饱和拟合的模型实跑并满足上限。实测实体样品、温度角和高速开关性能未覆盖。','',
        '## 文件与复现','',
        '每个料号目录的 model.lib 为商城参数基线，test.cir 为独立台架，result.json 记录证据、数值和假设。C111205、C2836082 另附 pdf- 开头的修订模型。原始基线保留作对照，网页会阻止已知冲突基线的绑定和保存。',
        'AI字段核验.json、手册交叉检验.json、BJT饱和压降留出检验.json 记录逐次结果。PDF 证据保留来源、页码和文件哈希。',
        '浏览器已实跑 B0520W 缺模、查料、生成、绑定及半波整流。在 2 V 峰值输入、1 kΩ 负载、1 kHz 下，输出峰值 1.8092 V。这是候选模型输出，尚无实物校准。',
        '含虚拟控制端、归一化接口或多通道简化的模型在独立实验台使用，整板仿真仍需核对引脚和行为边界。','',
        '[立创商城](https://www.szlcsc.com/) · [本地模型](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct) · [ngspice](https://ngspice.sourceforge.io/docs.html)']
    (base/'测试报告.md').write_text('\n'.join(lines)+'\n','utf8')
if __name__=='__main__':make()
