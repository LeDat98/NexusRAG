# Computes WCAG 2.x contrast for the OKLCH design tokens in docs/design/03_DESIGN_RULES.md.
# Usage: python3 docs/design/tools/contrast.py  (prints every pair, writes hex.json in the current directory)
import math, json, sys
def oklch_to_srgb(L,C,h):
    a=C*math.cos(math.radians(h)); b=C*math.sin(math.radians(h))
    l_=L+0.3963377774*a+0.2158037573*b; m_=L-0.1055613458*a-0.0638541728*b; s_=L-0.0894841775*a-1.2914855480*b
    l,m,s=l_**3,m_**3,s_**3
    r=4.0767416621*l-3.3077115913*m+0.2309699292*s; g=-1.2684380046*l+2.6097574011*m-0.3413193965*s; bb=-0.0041960863*l-0.7034186147*m+1.7076147010*s
    return [min(max(x,0),1) for x in (r,g,bb)]
def lum(lin): return 0.2126*lin[0]+0.7152*lin[1]+0.0722*lin[2]
def hexof(lin):
    def enc(x): return 12.92*x if x<=0.0031308 else 1.055*x**(1/2.4)-0.055
    return '#'+''.join(f'{round(enc(x)*255):02x}' for x in lin)
def cr(a,b):
    la,lb=lum(oklch_to_srgb(*a)),lum(oklch_to_srgb(*b)); hi,lo=max(la,lb),min(la,lb); return (hi+0.05)/(lo+0.05)
T = {
 'light': {
  'canvas':(0.982,0.004,100),'surface-1':(0.962,0.007,100),'surface-2':(1.0,0,0),'surface-sunken':(0.945,0.008,100),
  'border':(0.905,0.010,100),'border-strong':(0.80,0.012,100),
  'text-1':(0.23,0.015,155),'text-2':(0.42,0.018,155),'text-3':(0.53,0.018,155),
  'accent':(0.48,0.13,160),'accent-text':(0.44,0.12,160),'accent-subtle':(0.945,0.03,160),'on-accent':(0.99,0.004,160),
  'success':(0.47,0.12,155),'warning':(0.52,0.12,65),'danger':(0.52,0.19,25),'warning-subtle':(0.95,0.04,80),'danger-subtle':(0.95,0.03,25),
 },
 'dark': {
  'canvas':(0.195,0.010,155),'surface-1':(0.17,0.010,155),'surface-2':(0.235,0.012,155),'surface-sunken':(0.155,0.010,155),
  'border':(0.29,0.014,155),'border-strong':(0.38,0.016,155),
  'text-1':(0.93,0.010,105),'text-2':(0.78,0.014,120),'text-3':(0.66,0.016,140),
  'accent':(0.68,0.13,160),'accent-text':(0.76,0.12,160),'accent-subtle':(0.27,0.04,160),'on-accent':(0.17,0.02,160),
  'success':(0.74,0.13,155),'warning':(0.80,0.12,75),'danger':(0.72,0.15,25),'warning-subtle':(0.28,0.04,75),'danger-subtle':(0.28,0.04,25),
 }}
pairs=[('text-1','canvas',4.5),('text-2','canvas',4.5),('text-3','canvas',4.5),('text-1','surface-1',4.5),('text-2','surface-1',4.5),('text-3','surface-1',4.5),
 ('text-3','surface-2',4.5),('text-2','surface-sunken',4.5),('accent-text','canvas',4.5),('accent-text','surface-1',4.5),('accent-text','accent-subtle',4.5),('on-accent','accent',4.5),
 ('accent','canvas',3.0),('border-strong','canvas',3.0),('success','canvas',4.5),('warning','canvas',4.5),('danger','canvas',4.5),('warning','warning-subtle',4.5),('danger','danger-subtle',4.5),('text-1','surface-2',4.5)]
out={}
for mode,t in T.items():
    print('==',mode); out[mode]={k:hexof(oklch_to_srgb(*v)) for k,v in t.items()}
    for a,b,need in pairs:
        c=cr(t[a],t[b]); print(f'  {a:14s} on {b:14s} {c:5.2f}  need {need}  {"OK" if c>=need else "FAIL"}')
json.dump(out,open('hex.json','w'),indent=1)
