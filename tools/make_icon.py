# 產生 App 圖示：python3 tools/make_icon.py（需要 Pillow：pip install pillow）
from PIL import Image, ImageDraw, ImageFilter
import math
S=1024; img=Image.new("RGBA",(S,S),(0,0,0,0))
# shadow
sh=Image.new("RGBA",(S,S),(0,0,0,0)); d=ImageDraw.Draw(sh)
d.rounded_rectangle((100,118,924,942),radius=185,fill=(0,0,0,90)); sh=sh.filter(ImageFilter.GaussianBlur(18)); img.alpha_composite(sh)
# gradient body
grad=Image.new("RGBA",(S,S)); gp=grad.load()
for y in range(S):
    t=y/S; c=(int(59+(37-59)*t),int(130+(64-130)*t),int(246+(201-246)*t),255)
    for x in range(S): gp[x,y]=c
mask=Image.new("L",(S,S),0); ImageDraw.Draw(mask).rounded_rectangle((100,100,924,924),radius=185,fill=255)
img.paste(grad,(0,0),mask)
d=ImageDraw.Draw(img)
# calendar card
d.rounded_rectangle((230,250,794,800),radius=70,fill=(255,255,255,255))
d.rounded_rectangle((230,250,794,390),radius=70,fill=(239,68,68,255)); d.rectangle((230,330,794,390),fill=(239,68,68,255))
for x in (350,674): d.rounded_rectangle((x-22,205,x+22,310),radius=22,fill=(230,234,242,255))
# grid dots
for r in range(3):
    for c in range(5):
        cx=300+c*106; cy=460+r*95
        d.rounded_rectangle((cx-30,cy-24,cx+30,cy+24),radius=12,fill=(219,228,245,255))
# clock badge
cx,cy,R=690,700,190
d.ellipse((cx-R-14,cy-R-14,cx+R+14,cy+R+14),fill=(255,255,255,255))
d.ellipse((cx-R,cy-R,cx+R,cy+R),fill=(30,58,138,255))
for i in range(12):
    a=math.radians(i*30); r1=R-22; r2=R-(48 if i%3==0 else 36)
    d.line((cx+r1*math.sin(a),cy-r1*math.cos(a),cx+r2*math.sin(a),cy-r2*math.cos(a)),fill=(255,255,255,255),width=14 if i%3==0 else 8)
d.line((cx,cy,cx,cy-118),fill=(255,255,255,255),width=22)
d.line((cx,cy,cx+88,cy+40),fill=(250,204,21,255),width=22)
d.ellipse((cx-22,cy-22,cx+22,cy+22),fill=(255,255,255,255))
import os; OUT=os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","assets")
img.save(os.path.join(OUT,"icon.png"))
img.save(os.path.join(OUT,"AppIcon.icns"),sizes=[(16,16),(32,32),(64,64),(128,128),(256,256),(512,512),(1024,1024)])
