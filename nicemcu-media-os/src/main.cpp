// Frijol Media OS 1.1 — NiceMCU_32S (ESP32 clasico, sin PSRAM)
// JPG directo + video MJPEG (MP4 convertido en PC) + UNZIP en placa (SD).
// MP4/H264 NO se decodifica en placa.
#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include <TFT_eSPI.h>
#include <TJpg_Decoder.h>
#include <SdFat.h>
extern "C" {
#include "miniz.h"   // ROM ESP32: mz_inflate raw deflate + mz_crc32
}

TFT_eSPI tft;
SdFs sd;
FsFile file;
static const int SD_CS = 5;              // confirmado en Bruce con SD exFAT
static const int MAXF = 64;
String names[MAXF]; int nfiles = 0, sel = 0, top = 0;
uint8_t buf[32768];

bool jpgOut(int16_t x, int16_t y, uint16_t w, uint16_t h, uint16_t* bmp) {
  if (y >= tft.height()) return false;
  tft.pushImage(x, y, w, h, bmp);
  return true;
}
// Táctil CST816D I2C 0x15 SDA33 SCL32 (espejado: se invierte X)
bool touch(int &tx, int &ty) {
  Wire.beginTransmission(0x15); Wire.write(0x03);
  if (Wire.endTransmission(false) || Wire.requestFrom(0x15, 4) != 4) return false;
  uint8_t b[4]; for (int i=0;i<4;i++) b[i]=Wire.read();
  int x = ((b[0]&0x0F)<<8)|b[1], y = ((b[2]&0x0F)<<8)|b[3];
  if (!x && !y) return false;
  tx = map(y, 0, 320, 0, 319); ty = map(240 - x, 0, 240, 0, 239); // rotacion 1
  return true;
}
bool bootBtn() { return digitalRead(0) == LOW; }

void scan() {
  nfiles = 0;
  FsFile dir; if (!dir.open("/media")) return;
  FsFile f; char nm[96];
  while (f.openNext(&dir, O_RDONLY) && nfiles < MAXF) {
    f.getName(nm, sizeof(nm)); String s = nm; s.toLowerCase();
    if (!f.isDir() && (s.endsWith(".jpg")||s.endsWith(".jpeg")||s.endsWith(".mjpeg")||s.endsWith(".mjpg")||s.endsWith(".zip")))
      names[nfiles++] = String(nm);
    f.close();
  }
}
void menu() {
  tft.fillScreen(TFT_BLACK);
  tft.setTextColor(TFT_CYAN, TFT_BLACK); tft.setTextSize(2);
  tft.drawString("FRIJOL MEDIA OS", 10, 8);
  tft.setTextSize(1); tft.setTextColor(TFT_WHITE, TFT_BLACK);
  tft.drawString("Toca archivo / BOOT=abrir  ZIP=descomprimir", 10, 32);
  if (!nfiles) { tft.drawString("Sin JPG/MJPEG/ZIP en /media", 10, 70); return; }
  for (int i = 0; i < 7 && top+i < nfiles; i++) {
    int y = 52 + i*26;
    if (top+i == sel) tft.fillRect(4, y-3, 312, 24, 0x03A0);
    tft.setTextSize(2); tft.setTextColor(TFT_WHITE, top+i==sel?0x03A0:TFT_BLACK);
    tft.drawString(names[top+i].substring(0,24), 10, y);
  }
}
bool showJpg(const char* path) {
  if (!file.open(path, O_RDONLY)) return false;
  size_t n = file.read(buf, sizeof(buf)); file.close();
  tft.fillScreen(TFT_BLACK);
  return TJpgDec.drawJpg(0, 0, buf, n) == JDR_OK;
}
void playMjpeg(const char* path) {
  if (!file.open(path, O_RDONLY)) return;
  tft.fillScreen(TFT_BLACK);
  size_t len = 0; bool inFrame = false; uint32_t last = millis();
  while (true) {
    int c = file.read();
    if (c < 0) break;
    if (!inFrame) { if (c == 0xFF && file.peek() == 0xD8) { inFrame = true; len = 0; buf[len++]=0xFF; } continue; }
    if (len < sizeof(buf)) buf[len++] = c; else { inFrame=false; continue; }
    if (len >= 2 && buf[len-2]==0xFF && buf[len-1]==0xD9) {
      while (millis() - last < 83) delay(1);           // ~12 fps
      TJpgDec.drawJpg(0, 0, buf, len); last = millis(); inFrame = false;
      int x,y; if (bootBtn() || touch(x,y)) break;     // tocar/BOOT = salir
    }
  }
  file.close();
}
// ---------- UNZIP en placa: ZIP stored(0) + deflate(8), CRC32, sin zip64/cifrado ----------
static uint16_t rd16(const uint8_t*p){ return p[0]|(p[1]<<8); }
static uint32_t rd32(const uint8_t*p){ return p[0]|(p[1]<<8)|(p[2]<<16)|((uint32_t)p[3]<<24); }
static void msg(const char* a, const String& b="") {
  tft.fillScreen(TFT_BLACK); tft.setTextSize(2); tft.setTextColor(TFT_CYAN,TFT_BLACK);
  tft.drawString(a,10,20); tft.setTextSize(1); tft.setTextColor(TFT_WHITE,TFT_BLACK);
  tft.drawString(b.substring(0,52),10,55);
}
static bool mkdirs(String path) {           // crea padres de una ruta de archivo/carpeta
  for (int i=1;i<(int)path.length();i++) if (path[i]=='/') {
    String d=path.substring(0,i); if (!sd.exists(d.c_str())) sd.mkdir(d.c_str());
  }
  return true;
}
static String safeRel(String n) {           // anti path-traversal: nada fuera de destino
  n.replace('\\','/');
  while (n.startsWith("/")) n=n.substring(1);
  if (n.length()>1 && n[1]==':') n=n.substring(2);
  String out; int s=0;
  while (s<=(int)n.length()) { int e=n.indexOf('/',s); if(e<0)e=n.length();
    String part=n.substring(s,e);
    if (part.length() && part!="." && part!="..") { if(out.length())out+="/"; out+=part; }
    if (e>=(int)n.length()) break; s=e+1; }
  return out;
}
// Extrae una entrada: dataOff=offset datos, compSize, method, crc esperado -> dest
static bool extractOne(FsFile& z, uint32_t dataOff, uint32_t compSize, uint16_t method,
                       uint32_t crcExp, uint32_t uncSize, const String& dest) {
  mkdirs(dest);
  FsFile out; if (!out.open(dest.c_str(), O_WRONLY|O_CREAT|O_TRUNC)) return false;
  if (!z.seekSet(dataOff)) { out.close(); return false; }
  uint32_t crc=0, written=0, remain=compSize; bool ok=true;
  static uint8_t inb[4096], outb[4096];
  if (method==0) {                          // stored: copia tal cual
    while (remain && ok) { size_t want=min<uint32_t>(remain,sizeof(inb));
      int r=z.read(inb,want); if(r<=0){ok=false;break;}
      crc=mz_crc32(crc,inb,r); if(out.write(inb,r)!=(size_t)r)ok=false;
      written+=r; remain-=r; }
  } else if (method==8) {                   // deflate crudo via tinfl (ROM ESP32)
    static tinfl_decompressor decomp; tinfl_init(&decomp);
    size_t inAvail=0; const uint8_t* inPtr=inb; uint32_t dictPos=0;
    tinfl_status st=TINFL_STATUS_NEEDS_MORE_INPUT;
    while (st!=TINFL_STATUS_DONE && ok) {
      if (inAvail==0 && remain) { size_t want=min<uint32_t>(remain,sizeof(inb));
        int r=z.read(inb,want); if(r<=0){ok=false;break;}
        inPtr=inb; inAvail=r; remain-=r; }
      size_t inSize=inAvail, outSize=TINFL_LZ_DICT_SIZE-dictPos;
      mz_uint32 flags = remain ? TINFL_FLAG_HAS_MORE_INPUT : 0;
      st=tinfl_decompress(&decomp,inPtr,&inSize,buf,buf+dictPos,&outSize,flags);
      inPtr+=inSize; inAvail-=inSize;
      if (outSize) { crc=mz_crc32(crc,buf+dictPos,outSize);
        if(out.write(buf+dictPos,outSize)!=outSize)ok=false; written+=outSize;
        dictPos=(dictPos+outSize)&(TINFL_LZ_DICT_SIZE-1); }
      if (st<0) ok=false;
      if (st==TINFL_STATUS_NEEDS_MORE_INPUT && !remain && inAvail==0) ok=false;
    }
  } else ok=false;                          // bzip2/lzma/etc: no soportado
  out.close();
  if (!ok || written!=uncSize || crc!=crcExp) { sd.remove(dest.c_str()); return false; }
  return true;
}
bool unzipFile(const String& zipPath) {
  FsFile z; if (!z.open(zipPath.c_str(), O_RDONLY)) { msg("UNZIP: no abre",zipPath); delay(1500); return false; }
  uint32_t fsize=z.fileSize();
  // EOCD: buscar firma 0x06054b50 en los ultimos 64KB
  uint32_t tail=min<uint32_t>(fsize,65557); static uint8_t tb[4096];
  int64_t eocd=-1; uint32_t cdOff=0; uint16_t total=0;
  for (uint32_t pos=fsize-tail; pos<fsize && eocd<0; ) {
    size_t want=min<uint32_t>(sizeof(tb),fsize-pos);
    if(!z.seekSet(pos)||z.read(tb,want)!=(int)want) break;
    for (int i=(int)want-22;i>=0;i--) if (rd32(tb+i)==0x06054b50) {
      total=rd16(tb+i+10); cdOff=rd32(tb+i+16); eocd=pos+i; break; }
    if (want<sizeof(tb)) break; pos+=want-21;
  }
  if (eocd<0) { msg("UNZIP: ZIP invalido","sin directorio central"); z.close(); delay(1800); return false; }
  String base=zipPath; int sl=base.lastIndexOf('/'); if(sl>=0)base=base.substring(sl+1);
  if (base.endsWith(".zip")||base.endsWith(".ZIP")) base=base.substring(0,base.length()-4);
  String destDir="/media/"+safeRel(base); mkdirs(destDir+"/x");
  int okc=0, failc=0; uint32_t p=cdOff;
  for (int i=0;i<total;i++) {
    uint8_t h[46]; if(!z.seekSet(p)||z.read(h,46)!=46||rd32(h)!=0x02014b50){failc++;break;}
    uint16_t flags=rd16(h+8), method=rd16(h+10);
    uint32_t crc=rd32(h+16), comp=rd32(h+20), unc=rd32(h+24);
    uint16_t nl=rd16(h+28), xl=rd16(h+30), cl=rd16(h+32);
    uint32_t lho=rd32(h+42);
    char nm[160]; uint16_t nr=min<uint16_t>(nl,sizeof(nm)-1);
    if(!z.seekSet(p+46)||z.read(nm,nr)!=nr){failc++;break;} nm[nr]=0;
    p+=46+nl+xl+cl;
    String rel=safeRel(String(nm));
    if (!rel.length() || String(nm).endsWith("/")) continue;      // carpeta
    if ((flags&1)||comp==0xFFFFFFFF||unc==0xFFFFFFFF){failc++;continue;} // cifrado/zip64
    uint8_t lh[30]; if(!z.seekSet(lho)||z.read(lh,30)!=30||rd32(lh)!=0x04034b50){failc++;continue;}
    uint32_t dataOff=lho+30+rd16(lh+26)+rd16(lh+28);
    msg("UNZIP...", rel);
    if (extractOne(z,dataOff,comp,method,crc,unc,destDir+"/"+rel)) okc++; else failc++;
  }
  z.close();
  msg("UNZIP listo", String(okc)+" ok, "+String(failc)+" fallos -> "+destDir);
  delay(2200); return okc>0;
}
void openSel() {
  String p = "/media/" + names[sel], low = p; low.toLowerCase();
  if (low.endsWith(".zip")) { unzipFile(p); scan(); }
  else if (low.endsWith(".mjpeg") || low.endsWith(".mjpg")) playMjpeg(p.c_str());
  else { showJpg(p.c_str()); while (!bootBtn()) { int x,y; if (touch(x,y)) break; delay(30);} delay(250); }
  menu();
}
void setup() {
  Serial.begin(115200); pinMode(0, INPUT_PULLUP);
  Wire.begin(33, 32, 400000);
  tft.init(); tft.setRotation(1); tft.fillScreen(TFT_BLACK);
  TJpgDec.setJpgScale(1); TJpgDec.setSwapBytes(true); TJpgDec.setCallback(jpgOut);
  SPI.begin(18, 19, 23, SD_CS);                        // VSPI SD
  if (!sd.begin(SdSpiConfig(SD_CS, SHARED_SPI, SD_SCK_MHZ(20)))) {
    tft.setTextColor(TFT_RED); tft.setTextSize(2);
    tft.drawString("SD no monta (exFAT ok)", 10, 100); return;
  }
  scan(); menu();
}
void loop() {
  int x, y;
  if (touch(x, y)) {
    if (y >= 49 && y < 49+7*26) {
      int i = top + (y-49)/26;
      if (i < nfiles) { if (i == sel) openSel(); else { sel = i; menu(); } }
    } else if (y > 210) { sel = min(sel+1, max(nfiles-1,0)); if (sel>=top+7) top=sel-6; menu(); }
    delay(280);
  }
  if (bootBtn()) { openSel(); delay(300); }
  delay(20);
}
