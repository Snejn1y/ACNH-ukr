"""Put the Ukrainian «Степ К.К.» cover into the record, its item icon and the music player. Run from the project root."""
import sys; sys.path.insert(0,'tools')
from bntx import *
SRC='assets/src/cover_steppe_1024.png'; M='romfs/Model/'; OUT='assets/romfs/Model/'; X='.Nin_NX_NVN.zs'
def old(f,n): return next(image(*t[1:]) for t in textures(load(M+f+X)) if t[0]==n)
def put(f,n,im):
    d=load(M+f+X); r=replace(d,n,im); assert len(r)==len(d); save(OUT+f+X,r)
new=Image.open(SRC).convert('RGBA')
put('Layout_Audio_mjk_Cossack','mjk_Cossack',new.resize((512,512),Image.LANCZOS))
put('FtrMjkCossack','mBody_Alb',new.resize((384,384),Image.LANCZOS))
# icon: the cover hangs in a wooden frame; place it where the old one was, with the same tone
f='Layout_FtrIcon_mjk_Cossack'; ic=old(f,'mjk_Cossack'); l,t,w,h=16.75,20.75,94.5,86.75; K=8
def place(c):
    c=c.convert('RGB').resize((round(w*K),round(h*K)),Image.LANCZOS); b=Image.new('RGB',(128*K,128*K)); b.paste(c,(round(l*K),round(t*K)))
    return np.asarray(b.resize((128,128),Image.BOX)).astype(float)
was=place(old('Layout_Audio_mjk_Cossack','mjk_Cossack')); now=place(new); a=np.asarray(ic).astype(float).copy(); s=(slice(28,100),slice(25,104))
x0,x1,y0,y1=l+w*19/512,l+w*493/512,t+h*19/512,t+h*493/512
m=Image.new('L',(128*K,128*K)); m.paste(255,(round(x0*K),round(y0*K),round(x1*K),round(y1*K))); m=np.asarray(m.resize((128,128),Image.BOX))/255.
for k in range(3):
    q=np.polyfit(was[s][...,k].ravel(),a[s][...,k].ravel(),2); a[...,k]=a[...,k]*(1-m)+np.polyval(q,now[...,k]).clip(0,255)*m
put(f,'mjk_Cossack',Image.fromarray(a.round().astype('uint8')))
