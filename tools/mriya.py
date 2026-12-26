"""Matryoshka -> An-225 «Мрія» statuette (model and art made by the owner in Claude 3D Builds, assets/src/mriya).
5 variants differ in the stand's colour. Run from the project root."""
import sys; sys.path.insert(0,'tools')
from bntx import *
SRC='assets/src/mriya/'; X='.Nin_NX_NVN.zs'; GREY=np.array([155,159,167.])
STAND=[(155,159,167),(232,184,62),(52,104,190),(142,92,56),(84,150,84)]   # grey, yellow, blue, brown, green
def pic(n): return np.asarray(Image.open(SRC+n).convert('RGBA')).astype(float)
def img(a): return Image.fromarray(a.round().clip(0,255).astype('uint8'))
def write(f,**tex):
    d=load('romfs/Model/'+f+X); n=len(d)
    for k,v in tex.items(): d=replace(d,k,v)
    assert len(d)==n; save('assets/romfs/Model/'+f+X,d)
new=load(SRC+'FtrMatryoshka'+X); assert len(new)==len(load('romfs/Model/FtrMatryoshka'+X)); save('assets/romfs/Model/FtrMatryoshka'+X,new)
alb=pic('mReBody_Alb.png'); stand=np.abs(alb[...,:3]-alb[250,250,:3]).max(2)<6
def icon(size,c):
    a=pic(f'FtrMatryoshka_icon_{size}.png'); r,g,b=a[...,0],a[...,1],a[...,2]; y=np.arange(size)[:,None]/size; x=y.T
    m=((b-r)/8).clip(0,1)*(((b-r)<45)&((y>.63)|((y>.545)&(x>.35)&(x<.505)))); lum=a[...,:3].mean(2)/GREY.mean()
    t=np.array(c)[None,None]*lum[...,None]; t+=np.maximum(lum-1,0)[...,None]*60
    if tuple(c)!=STAND[0]: a[...,:3]=a[...,:3]*(1-m[...,None])+t*m[...,None]
    a[a[...,3]==0,:3]=0; return img(a)
for i,c in enumerate(STAND):
    t=alb.copy(); 
    if i: t[stand,:3]=c
    write(f'FtrMatryoshkaReBody{i}',mReBody_Alb=img(t),mReBody_Mix=img(pic('mReBody_Mix.png')),mReBody_Nrm=img(pic('mReBody_Nrm.png')),mReBody_OP=img(pic('mReBody_OP.png')))
    write(f'Layout_FtrIcon_FtrMatryoshka_Remake_{i}_0',**{f'FtrMatryoshka_Remake_{i}_0':icon(128,c)})
write('Layout_DIYRecipeIcon_FtrMatryoshka',FtrMatryoshka=icon(256,STAND[0]))
