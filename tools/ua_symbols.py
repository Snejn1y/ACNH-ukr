"""Russian symbols -> Ukrainian: catalogue flag, ПРИВІТ tee (fabric + 2 icons), title card. Run from the project root."""
import sys,io,struct; sys.path[:0]=['tools','.']
from bntx import *
from PIL import ImageDraw,ImageFont,ImageFilter
from scipy.ndimage import map_coordinates,gaussian_filter,label
from scipy.optimize import least_squares,minimize
from acnhua.formats.sarc import read_sarc
X='.Nin_NX_NVN.zs'
def old(f,n): return next(image(*t[1:]) for t in textures(load('romfs/'+f+X)) if t[0]==n)
def put(f,n,a):
    d=load('romfs/'+f+X); r=replace(d,n,Image.fromarray(np.asarray(a).round().clip(0,255).astype('uint8'))); assert len(r)==len(d); save('assets/romfs/'+f+X,r)

# 1. flag
a=np.asarray(old('Layout/LCatalogNationalFlag','Nf_RU^w')).copy(); a[:25]=(0,87,183,255); a[25:]=(255,215,0,255)
put('Layout/LCatalogNationalFlag','Nf_RU^w',a)

# 2. title card, in the game's own Seurat font; size, weight and glow are fitted to the original caption
F0='Layout/MovieNookIncLogo'; N='MoviePresents_EUru^w'; src=np.asarray(old(F0,N)).astype(float)
raw=bytes(dict(read_sarc(load('romfs/Font/ScalableFont.sarc.zs')).files)['nintendoP_Seurat-B.bfttf']); k=(len(raw)-8)//4
font=struct.pack(f'>{k}I',*(w^0x49621806 for w in struct.unpack(f'>{k}I',raw[8:8+4*k]))); K=4
def draw(text,size,stroke,track,cx,base):
    ft=ImageFont.truetype(io.BytesIO(font),size*K); im=Image.new('L',(800*K,80*K)); d=ImageDraw.Draw(im)
    w=sum(ft.getlength(c)+track*K for c in text)-track*K; x=cx*K-w/2
    for c in text: d.text((x,base*K),c,font=ft,fill=255,anchor='ls',stroke_width=round(stroke*K),stroke_fill=255); x+=ft.getlength(c)+track*K
    return np.asarray(im.resize((800,80),Image.BOX))/255.
white=((src[...,0]-60)/195).clip(0,1)*(src[...,3]/255); T='Произведено компанией'
def cost(p): return ((draw(T,*p)-white)**2).mean()
best=min((cost((s,st,tr,398,b)),s,st,tr,398,b) for s in(50,52,54,56) for st in(.25,.75) for tr in(3,5,7,9) for b in(58,60))
r=minimize(lambda p:cost(p),best[1:],method='Nelder-Mead',options={'maxiter':160,'initial_simplex':np.array(best[1:])+np.vstack([np.zeros(5),np.diag([1.5,.5,.7,2,1.5])])}); p=r.x
print('caption fit',best[0],r.fun,p.round(2))
c0=draw(T,*p); c1=draw('Створено компанією',*p)
g=min((np.abs(np.maximum(c0,(gaussian_filter(c0,s)*m).clip(0,1))*255-src[...,3]).mean(),s,m) for s in(3,4,5,6,7) for m in(.6,.8,1,1.2,1.5,2)); print('glow',g)
glow=src[(src[...,3]>40)&(src[...,3]<160)&(white<.05)][:,:3].mean(0); print('glow colour',glow.round())
al=np.maximum(c1,(gaussian_filter(c1,g[1])*g[2]).clip(0,1)); f=(c1/np.maximum(al,1e-6))[...,None]
put(F0,N,np.dstack([glow*(1-f)+255*f,al*255]))

# 3. tee: ПРИВЕТ -> ПРИВІТ with the print's own letters; І is the left half of Е, mirrored
def coverage(im,box,bg):
    x0,y0,x1,y1=box; q=im[y0:y1,x0:x1,:3]; r=np.zeros(im.shape[:2]); wh=np.percentile(q[...,0],98)
    r[y0:y1,x0:x1]=((q[...,0]-bg[y0:y1,x0:x1,0])/(wh-bg[y0:y1,x0:x1,0])).clip(0,1); return r
def inpaint(im,hole):
    o=im.copy(); y=np.arange(im.shape[0])
    for x in np.flatnonzero(hole.any(0)):
        g=~hole[:,x]
        for c in range(3): o[hole[:,x],x,c]=np.interp(y[hole[:,x]],y[g],im[g,x,c])
    for _ in range(400):
        m=(np.roll(o,1,0)+np.roll(o,-1,0)+np.roll(o,1,1)+np.roll(o,-1,1))/4; o[hole]=m[hole]
    return o
M='Model/TopsTexTopTshirtsHHellors0'; al0=np.asarray(old(M,'mTops_Alb')).astype(float); box=(185,69,298,93)
hole=np.zeros(al0.shape[:2],bool); hole[box[1]:box[3],box[0]:box[2]]=True; base=inpaint(al0,hole); cov=coverage(al0,box,base)
new=np.zeros_like(cov); O=180
def mv(l,r,s): new[:,O+l+s:O+r+s]=np.maximum(new[:,O+l+s:O+r+s],cov[:,O+l:O+r])
mv(5,79,3)
half=cov[:,O+79:O+85]; I=np.hstack([half,half[:,-2::-1]]); new[:,O+83:O+94]=np.maximum(new[:,O+83:O+94],I)
mv(96,116,-1)
def compose(im,b,c,wh): return np.dstack([b[...,:3]*(1-c[...,None])+wh*c[...,None],im[...,3]])
wh=np.percentile(al0[box[1]:box[3],box[0]:box[2],:3].reshape(-1,3),98,0); put(M,'mTops_Alb',compose(al0,base,new,wh))

# icons: find how the printed word bends on the shirt from the old word, then print the new one the same way
def icon(f,box,xt,xb,yt,yb):
    n='TopsTexTopTshirtsHHellors0'; im=np.asarray(old(f,n)).astype(float); H,W=im.shape[:2]; x0,y0,x1,y1=box
    u=np.array([11.5,22.5,31,46,58,67,84,105.5])/60-1; hole=np.zeros((H,W),bool); hole[y0:y1,x0:x1]=True
    m=hole&(im[...,0]>75); m=gaussian_filter(m.astype(float),.8)>.12; b=inpaint(im,m&hole); t=coverage(im,box,b)
    yy,xx=np.mgrid[y0:y1,x0:x1].astype(float)
    P0=np.r_[np.polyfit(u,xt,3),np.polyfit(u,xb,3),np.polyfit(u,yt,2),np.polyfit(u,yb,2)]
    us=np.linspace(0,120,1201); uu=us/60-1
    def warp(p,c,blur):
        a,b_,q,s=p[:4],p[4:8],p[8:11],p[11:14]; X0,X1,Y0,Y1=(np.polyval(v,uu) for v in(a,b_,q,s))
        U=np.zeros_like(xx); V=np.zeros_like(xx); v=np.full_like(xx,.5)
        for i in range(yy.shape[0]):
            for j in range(3):
                vv=(yy[i]-np.interp(U[i],us,Y0))/np.interp(U[i],us,Y1-Y0) if j else (yy[i]-Y0.mean())/(Y1-Y0).mean()
                xs=X0[None]*(1-vv[:,None])+X1[None]*vv[:,None]; U[i]=us[np.abs(xs-xx[i][:,None]).argmin(1)]; V[i]=vv
        return map_coordinates(gaussian_filter(c,blur),[72+18.5*V-.5+.5,O+U-.5],order=1)
    q=t[y0:y1,x0:x1]; tr=lambda p:(warp(p,cov,.45)-q).ravel(); e0=(tr(P0)**2).mean()
    P=P0
    r=least_squares(tr,P0,diff_step=.02,max_nfev=25,x_scale=np.maximum(np.abs(P0),1)); 
    if (r.fun**2).mean()<e0: P=r.x
    print(f,'warp error',round(e0,4),'->',round((tr(P)**2).mean(),4))
    c=np.zeros((H,W)); w=((warp(P,new,.3)-.5)*1.5+.56).clip(0,1)
    lim=gaussian_filter((q>.35).astype(float),.8)>.05; xs=np.arange(q.shape[1])   # stay between the old word's ends: beyond them the shirt turns away
    for i in range(q.shape[0]):
        e=np.flatnonzero(lim[max(0,i-1):i+2].any(0)); w[i]*=(xs>=e[0])&(xs<=e[-1]) if len(e) else 0
    lab,n_=label(w>.25)   # specks left by the warp at the edge
    for i in range(1,n_+1):
        if (lab==i).sum()<9: w[lab==i]=0
    c[y0:y1,x0:x1]=w; wh=np.percentile(im[y0:y1,x0:x1,:3].reshape(-1,3),97,0)
    put(f,n,compose(im,b,c,wh))
icon('Model/Layout_ClosetIcon_TopsTexTopTshirtsHHellors0',(64,80,192,112),np.array([11.5,17.5,26.5,47.5,64,77,102.5,122])+60,np.array([7.5,14,26,46,63,77,104,127])+60,np.array([10.5,9.5,9,7.5,7.5,7.5,8.5,10.5])+75,np.array([35.5,35,34.5,34.5,34.5,34.5,34.5,34.5])+75)
icon('Model/Layout_FtrIcon_TopsTexTopTshirtsHHellors0',(35,44,89,63),np.array([6.5,8.5,11.5,19,25.5,30.5,42,53])+30,np.array([5,7.2,10.5,18,24.5,30.5,42,54])+30,np.array([5.2,5,4.6,4.4,4.4,4.6,5.2,6])+42,np.array([16.5,16.5,16.5,17,17,17,17.6,17.6])+42)
