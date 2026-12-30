import re

s = open(r'G:\msm8974\device\qcom\msm8974-liquid\dts\decompiled-liquid-v2.dts', encoding='utf-8', errors='replace').read()
for m in re.finditer(r'regulator-name = "(8941_[^"]+|8841_[^"]+)"', s):
    st = m.start()
    ctx = s[max(0, st - 500):st + 600]
    name = m.group(1)
    mn = re.findall(r'regulator-min-microvolt = <([^>]+)>', ctx)
    mx = re.findall(r'regulator-max-microvolt = <([^>]+)>', ctx)
    iv = re.findall(r'qcom,init-voltage = <([^>]+)>', ctx)
    always = 'regulator-always-on' in ctx
    boot = 'regulator-boot-on' in ctx
    status = re.findall(r'status = "([^"]+)"', ctx)
    print(f'{name:12s} min={mn[-1] if mn else "?":10s} max={mx[-1] if mx else "?":10s} init={iv[-1] if iv else "?":10s} always={always} boot={boot} status={status[-1] if status else "?"}')
