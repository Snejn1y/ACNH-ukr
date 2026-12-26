"""Read textures (BNTX, block-linear) out of ACNH .Nin_NX_NVN.zs models."""
import struct, zstandard, numpy as np, texture2ddecoder as D
from PIL import Image
# fmt>>8 : (blkw, blkh, bytes per block)
F={0x0b:(1,1,4),0x0c:(1,1,4),0x02:(1,1,1),0x07:(1,1,2),0x09:(1,1,2),0x1a:(4,4,8),0x1b:(4,4,16),0x1c:(4,4,16),0x1d:(4,4,8),0x1e:(4,4,16),0x1f:(4,4,16),0x20:(4,4,16)}
A=[(4,4),(5,4),(5,5),(6,5),(6,6),(8,5),(8,6),(8,8),(10,5),(10,6),(10,8),(10,10),(12,10),(12,12)]
for k,(w,h) in enumerate(A): F[0x2d+k]=(w,h,16)
def load(p): return zstandard.ZstdDecompressor().decompress(open(p,'rb').read(),max_output_size=1<<28)
def deswizzle(d,w,h,bpp,bhl):
    H=1<<bhl; pw=(w*bpp+63)//64
    y=np.arange(h)[:,None]; x=np.arange(w*bpp)[None,:]
    a=(y//(8*H))*(pw*512*H)+(x//64)*512*H+((y%(8*H))//8)*512
    a=a+((x%64)//32)*256+((y%8)//2)*64+((x%32)//16)*32+(y%2)*16+(x%16)
    b=np.frombuffer(d,np.uint8); a=np.minimum(a,len(b)-1)
    return b[a].tobytes()
def textures(d):
    p=0
    while True:
        p=d.find(b'BNTX\0\0\0\0',p)
        if p<0: return
        n,=struct.unpack_from('<I',d,p+0x24); tab,=struct.unpack_from('<q',d,p+0x28)
        for i in range(n):
            q,=struct.unpack_from('<q',d,p+tab+8*i); b=p+q
            if d[b:b+4]!=b'BRTI': continue
            tile,=struct.unpack_from('<H',d,b+0x12); fmt,=struct.unpack_from('<I',d,b+0x1c)
            w,h=struct.unpack_from('<ii',d,b+0x24); bhl=struct.unpack_from('<I',d,b+0x34)[0]&7
            size,=struct.unpack_from('<I',d,b+0x50)
            no,=struct.unpack_from('<q',d,b+0x60); po,=struct.unpack_from('<q',d,b+0x70)
            nl,=struct.unpack_from('<H',d,p+no); name=d[p+no+2:p+no+2+nl].decode()
            off,=struct.unpack_from('<q',d,p+po)
            yield name,fmt,w,h,bhl,d[p+off:p+off+size]
        p+=8
def image(fmt,w,h,bhl,raw):
    t=fmt>>8; bw,bh,bpp=F[t]; W=(w+bw-1)//bw; Hh=(h+bh-1)//bh
    # mip 0 may use a smaller block height than stored only for tiny images
    while bhl>0 and Hh<=8*(1<<(bhl-1)): bhl-=1
    r=deswizzle(raw,W,Hh,bpp,bhl)
    if t in(0x0b,): return Image.frombytes('RGBA',(w,h),r)
    if t==0x0c: return Image.frombytes('RGBA',(w,h),r,'raw','BGRA')
    if t==0x02: return Image.frombytes('L',(w,h),r).convert('RGBA')
    if t in(0x07,0x09): return Image.frombytes('L',(w,h),r[::2]).convert('RGBA')
    if t>=0x2d: o=D.decode_astc(r,w,h,bw,bh)
    elif t==0x1a: o=D.decode_bc1(r,w,h)
    elif t==0x1c or t==0x1b: o=D.decode_bc3(r,w,h)
    elif t==0x1d: o=D.decode_bc4(r,w,h)
    elif t==0x1e: o=D.decode_bc5(r,w,h)
    elif t==0x1f: o=D.decode_bc6(r,w,h)
    else: o=D.decode_bc7(r,w,h)
    return Image.frombytes('RGBA',(w,h),o,'raw','BGRA')


# --- writing: same size, same format, same place in the file ---
def _swizzle_index(w, h, bpp, bhl):
    H=1<<bhl; pw=(w*bpp+63)//64
    y=np.arange(h)[:,None]; x=np.arange(w*bpp)[None,:]
    a=(y//(8*H))*(pw*512*H)+(x//64)*512*H+((y%(8*H))//8)*512
    return a+((x%64)//32)*256+((y%8)//2)*64+((x%32)//16)*32+(y%2)*16+(x%16)
def _encode(t, im):
    w,h=im.size; W,Hh=(w+3)//4*4,(h+3)//4*4
    a=np.pad(np.asarray(im.convert('RGBA')),((0,Hh-h),(0,W-w),(0,0)),'edge')
    if t==0x1a:
        import etcpak
        return etcpak.compress_bc1(np.ascontiguousarray(a).tobytes(),W,Hh)
    if t==0x2d:
        import astc_encoder as E
        c=E.ASTCContext(E.ASTCConfig(E.ASTCProfile.LDR_SRGB,4,4,1,quality=98))
        return c.compress(E.ASTCImage(E.ASTCType.U8,W,Hh,data=np.ascontiguousarray(a).tobytes()),E.ASTCSwizzle.from_str('rgba'))
    if t==0x20:
        import etcpak
        q=etcpak.BC7CompressBlockParams(); q.m_uber_level=4; q.m_max_partitions=64
        return etcpak.compress_bc7(np.ascontiguousarray(a).tobytes(),W,Hh,q)
    if t in(0x1d,0x1e):         # BC4 / BC5 (signed): one flat colour only, r and g taken as raw bytes
        c=a.reshape(-1,4); assert (c==c[0]).all(),'only flat BC4/BC5 images'
        ch=lambda v:bytes([v,v])+bytes(6)
        return (ch(int(c[0,0])) if t==0x1d else ch(int(c[0,0]))+ch(int(c[0,1])))*((W//4)*(Hh//4))
    raise ValueError(f'cannot encode format {t:#x}')
def replace(d, name, im):
    """Decompressed model bytes with texture `name` (BC1, BC7 or ASTC 4x4) and all its mips redrawn from `im`."""
    d=bytearray(d); p=0; done=0
    while (p:=d.find(b'BNTX\0\0\0\0',p))>=0:
        n,=struct.unpack_from('<I',d,p+0x24); tab,=struct.unpack_from('<q',d,p+0x28)
        for i in range(n):
            b=p+struct.unpack_from('<q',d,p+tab+8*i)[0]; no,=struct.unpack_from('<q',d,b+0x60)
            nl,=struct.unpack_from('<H',d,p+no)
            if d[p+no+2:p+no+2+nl].decode()!=name: continue
            mips,=struct.unpack_from('<H',d,b+0x16); t=struct.unpack_from('<I',d,b+0x1c)[0]>>8
            w,h=struct.unpack_from('<ii',d,b+0x24); bhl0=struct.unpack_from('<I',d,b+0x34)[0]&7
            size,=struct.unpack_from('<I',d,b+0x50); po,=struct.unpack_from('<q',d,b+0x70)
            offs=[struct.unpack_from('<q',d,p+po+8*k)[0] for k in range(mips)]; end=offs[0]+size
            for k,o in enumerate(offs):
                mw,mh=max(1,w>>k),max(1,h>>k); m=im if im.size==(mw,mh) else im.resize((mw,mh),Image.LANCZOS)
                bw,bh,bpp=F[t]; W,Hh=(mw+bw-1)//bw,(mh+bh-1)//bh; bhl=bhl0
                while bhl>0 and Hh<=8*(1<<(bhl-1)): bhl-=1
                idx=_swizzle_index(W,Hh,bpp,bhl); room=(offs[k+1] if k+1<mips else end)-o
                assert idx.max()<room,(name,k)
                e=np.frombuffer(_encode(t,m),np.uint8); assert e.size==idx.size
                buf=np.frombuffer(bytes(d[p+o:p+o+room]),np.uint8).copy(); buf[idx.ravel()]=e
                d[p+o:p+o+room]=buf.tobytes()
            done+=1
        p+=8
    assert done==1,(name,done)
    return bytes(d)
def save(path, d): open(path,'wb').write(zstandard.ZstdCompressor(level=19).compress(d))
