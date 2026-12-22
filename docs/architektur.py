# Erzeugt docs/architektur.drawio und docs/architektur.svg aus derselben Beschreibung.
# Aufruf im Repo-Ordner: python docs/architektur.py docs
import html, sys, os
out=sys.argv[1]
cells=[]; svg=[]; n=[0]; G={}
def nid(): n[0]+=1; return f"c{n[0]}"
C=dict(client=("#dae8fc","#6c8ebf"),app=("#d5e8d4","#82b366"),crypto=("#ffe6cc","#d79b00"),vol=("#fff2cc","#d6b656"),
       ext=("#f5f5f5","#666666"),av=("#f8cecc","#b85450"),gh=("#e1d5e7","#9673a6"),white=("#ffffff","#999999"))
FONT="Helvetica, Arial, sans-serif"
E=html.escape
def tw(s,size,bold=False): return len(s)*size*(0.60 if bold else 0.53)
def wrap(s,width,size,bold=False):
    lines=[];cur=""
    for w in s.split(" "):
        t=(cur+" "+w).strip()
        if tw(t,size,bold)<=width or not cur: cur=t
        else: lines.append(cur);cur=w
    if cur: lines.append(cur)
    return lines
def svgtext(lines,x,y,w,h,anchor="middle",valign="middle"):
    # lines: list of (text,size,bold)
    lh=[s*1.25 for _,s,_ in lines]; total=sum(lh)
    cy=y+(h-total)/2 if valign=="middle" else y
    tx=x+w/2 if anchor=="middle" else x
    for (t,s,b),l in zip(lines,lh):
        cy+=l
        svg.append(f'<text x="{tx:.1f}" y="{cy-l*0.27:.1f}" font-family="{FONT}" font-size="{s}" text-anchor="{anchor}"{" font-weight=\"bold\"" if b else ""} fill="#1a1a1a">{E(t)}</text>')
def box(x,y,w,h,title,body="",col="app",cyl=False,lines=None):
    i=nid(); f,s=C[col]; G[i]=(x,y,w,h)
    if lines:
        v=f"<b>{E(title)}</b><div style=\"text-align:left\">"+"<br>".join(E(l) for l in lines)+"</div>"
    else:
        v=f"<b>{E(title)}</b>"+(f"<br><font style=\"font-size:11px\">{E(body)}</font>" if body else "")
    shape="shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=10;" if cyl else "rounded=1;arcSize=8;"
    cells.append(f'<mxCell id="{i}" value="{E(v)}" style="{shape}whiteSpace=wrap;html=1;fillColor={f};strokeColor={s};fontSize=12;spacing=6;" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    if cyl:
        r=10; rx=w/2
        svg.append(f'<path d="M{x},{y+r} A{rx},{r} 0 0 1 {x+w},{y+r} L{x+w},{y+h-r} A{rx},{r} 0 0 1 {x},{y+h-r} Z" fill="{f}" stroke="{s}"/>')
        svg.append(f'<path d="M{x},{y+r} A{rx},{r} 0 0 0 {x+w},{y+r}" fill="none" stroke="{s}"/>')
        ty,th=y+2*r,h-3*r
    else:
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{f}" stroke="{s}"/>'); ty,th=y,h
    L=[(t,12,True) for t in wrap(title,w-12,12,True)]
    if lines:
        svgtext(L,x,ty+8,w,len(L)*15,valign="top")
        svgtext([(l,11,False) for l in lines],x+14,ty+16+len(L)*15,w,0,anchor="start",valign="top")
    else:
        if body: L+= [(t,11,False) for t in wrap(body,w-12,11)]
        svgtext(L,x,ty,w,th)
    return i
def group(x,y,w,h,title,col,dashed=False):
    i=nid(); f,s=C[col]; G[i]=(x,y,w,h)
    cells.append(f'<mxCell id="{i}" value="{E(title)}" style="rounded=1;arcSize=2;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingLeft=12;spacingTop=4;fontStyle=1;fontSize=14;fillColor={f};strokeColor={s};{"dashed=1;" if dashed else ""}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{f}" stroke="{s}"{" stroke-dasharray=\"6 4\"" if dashed else ""}/>')
    svg.append(f'<text x="{x+12}" y="{y+22}" font-family="{FONT}" font-size="14" font-weight="bold" fill="#1a1a1a">{E(title)}</text>')
    return i
def text(x,y,w,h,v,size=12,bold=False,color="#1a1a1a",bg=False,align="left"):
    i=nid()
    cells.append(f'<mxCell id="{i}" value="{E(v)}" style="text;html=1;whiteSpace=wrap;align={align};verticalAlign=middle;fontSize={size};fontColor={color};{"fontStyle=1;" if bold else ""}{"labelBackgroundColor=#ffffff;" if bg else ""}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    lines=v.split("\n")
    lh=size*1.25; cy=y+(h-lh*len(lines))/2
    for l in lines:
        cy+=lh
        if bg:
            ww=tw(l,size,bold)+6; bx=(x+w/2-ww/2) if align=="center" else x-3
            svg.append(f'<rect x="{bx:.1f}" y="{cy-lh+1:.1f}" width="{ww:.1f}" height="{lh:.1f}" fill="#ffffff"/>')
        tx=x+w/2 if align=="center" else x
        svg.append(f'<text x="{tx:.1f}" y="{cy-lh*0.27:.1f}" font-family="{FONT}" font-size="{size}" text-anchor="{"middle" if align=="center" else "start"}"{" font-weight=\"bold\"" if bold else ""} fill="{color}">{E(l)}</text>')
def edge(a,b,ex,ey,nx,ny,pts=(),dashed=False):
    i=nid()
    x,y,w,h=G[a]; sx,sy=x+w*ex,y+h*ey
    x,y,w,h=G[b]; tx,ty=x+w*nx,y+h*ny
    P=[(sx,sy),*pts,(tx,ty)]
    p='<Array as="points">'+"".join(f'<mxPoint x="{px}" y="{py}"/>' for px,py in pts)+'</Array>' if pts else ""
    cells.append(f'<mxCell id="{i}" value="" style="edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=1;strokeColor=#555555;exitX={ex};exitY={ey};exitDx=0;exitDy=0;exitPerimeter=0;entryX={nx};entryY={ny};entryDx=0;entryDy=0;entryPerimeter=0;{"dashed=1;" if dashed else ""}" edge="1" parent="1" source="{a}" target="{b}"><mxGeometry relative="1" as="geometry">{p}</mxGeometry></mxCell>')
    # Pfeilspitze
    (x1,y1),(x2,y2)=P[-2],P[-1]
    d=" ".join(f"{'M' if k==0 else 'L'}{px:.1f},{py:.1f}" for k,(px,py) in enumerate(P[:-1]))
    import math
    ang=math.atan2(y2-y1,x2-x1); L=9
    bx,by=x2-L*math.cos(ang),y2-L*math.sin(ang)
    d+=f" L{bx:.1f},{by:.1f}"
    svg.append(f'<path d="{d}" fill="none" stroke="#555555" stroke-width="1.3"{" stroke-dasharray=\"6 4\"" if dashed else ""}/>')
    px,py=-math.sin(ang)*4.5,math.cos(ang)*4.5
    svg.append(f'<path d="M{x2:.1f},{y2:.1f} L{bx+px:.1f},{by+py:.1f} L{bx-px:.1f},{by-py:.1f} Z" fill="#555555"/>')

W,H=1360,970
text(20,8,1000,30,"SlipSnap – Architektur",20,True)
text(20,38,1320,22,"Ein Docker-Container im Heimnetz. Alles läuft lokal; Internet nur für optionale Backups (OneDrive, Google Drive), den E-Mail-Import und die KI-Erkennung.",12,color="#555555")

group(20,70,240,560,"Handy / PC (Browser)","client")
pwa=box(40,110,200,70,"PWA (Vanilla JS)","Service Worker, als App auf dem Home-Bildschirm","client")
box(40,195,200,50,"Kamera / Datei-Upload","Fotos, PDFs, HEIC","client")
box(40,260,200,70,"Teilen-Menü","Share Target (Android) · iOS-Kurzbefehl mit Upload-Schlüssel","client")
box(40,345,200,70,"Passkey (WebAuthn + PRF)","Face ID / Fingerabdruck, liefert den Benutzerschlüssel","client")
box(40,430,200,60,"Drucken / Als PDF","über das Teilen-Menü","client")
box(40,505,200,105,"iCloud Drive","Backup am Handy herunterladen und in der Dateien-App sichern (Apple hat keine Server-Schnittstelle)","client")

group(300,70,740,880,"Unraid-Server (Heimnetz)","ext")
cont=group(320,105,700,575,"Container SlipSnap · ghcr.io/rensda/slipsnap · Python 3.14 · läuft als 99:100 · read-only","app")
uv=box(340,145,660,50,"Uvicorn + FastAPI · HTTPS :8443","CSP · Origin-Prüfung bei schreibenden Aufrufen · Sitzungen nur im Arbeitsspeicher · Hinweise für Admins (Zertifikat, Backup, Platz)")
box(340,215,206,115,"Anmeldung","Passkeys, Benutzer und Admin, Wiederherstellungs­schlüssel, Upload-Schlüssel".replace("\u00ad",""))
box(567,215,206,115,"Dokumente","Erfassen, Kategorien, Arten, Jahr/Monat, smarte Suche, Favoriten, Trends, Papierkorb, Protokoll")
box(794,215,206,115,"Export","PDF (durchsuchbar), Drucken, ZIP mit PDFs + Übersicht.csv")
prep=box(340,350,206,130,"Aufbereitung beim Erfassen","PDF entschärfen · Bild dekodieren, EXIF/GPS entfernen · Duplikate per SHA-256 · sofort verschlüsselt ablegen")
ocrw=box(567,350,206,130,"OCR-Worker","Foto drehen, begradigen, zuschneiden ohne Textverlust, max. 3000 px · RapidOCR (ONNX) + Tesseract, Poppler · Händler, Datum, Betrag, Art, Kategorie · RKSV-Code (zxing-cpp) · optional KI")
bg=box(794,350,206,130,"Hintergrunddienste","E-Mail-Import (IMAP): AGB & Co. weglassen, Rechnung im Mailtext → PDF (WeasyPrint, lädt nichts nach) · Backups nach Zeitplan, mit Nachholen und Belegprüfung · Papierkorb (30 Tage)")
cr=box(340,500,660,136,"Verschlüsselung (AES-256-GCM · HKDF · Argon2id)",col="crypto",lines=[
 "• Master-Schlüssel (/keys) → Datenbank-Schlüssel (SQLCipher) und Familienschlüssel",
 "• Benutzerschlüssel pro Person, nur im Arbeitsspeicher: per Passkey, Passphrase, Wiederherstellungs- oder Upload-Schlüssel",
 "• Dokumentschlüssel pro Dokument: verschlüsselt Dateien, Metadaten und erkannten Text",
 "\u00a0\u00a0\u00a0– „für alle“: eingepackt mit dem Familienschlüssel",
 "\u00a0\u00a0\u00a0– „nur für mich“: eingepackt mit dem Benutzerschlüssel (auch Admins können es nicht lesen)",
 "• Backups: als Ganzes mit der Backup-Passphrase verschlüsselt (Argon2id), enthalten auch den Master-Schlüssel"])
data=box(340,705,220,90,"/data","slipsnap.db (SQLCipher) · files/ (verschlüsselt) · backups/","vol",True)
keys=box(575,705,125,90,"/keys","master.key (separat sichern!)","vol",True)
certs=box(715,705,135,90,"/certs (nur lesen)","fullchain.pem, privkey.pem","vol",True)
bk=box(865,705,155,90,"/backup (optional)","Ordner / NFS-Freigabe, in Unraid eingebunden","vol",True)
av=box(340,845,260,80,"Container ClamAV (optional)","clamav/clamav · clamd TCP 3310","av")

group(1080,70,260,130,"Heimnetz","ext",True)
lan=box(1100,105,220,75,"Backup-Ziele im Netz","SMB 2/3 · SFTP (Host-Schlüssel wird gemerkt)","ext")
group(1080,230,260,345,"Internet (optional)","ext",True)
imap=box(1100,265,220,60,"E-Mail-Postfächer","IMAP, ein oder mehrere Konten, neue Mails","ext")
od=box(1100,340,220,60,"OneDrive","Microsoft Graph, OAuth (eigene App-Registrierung)","ext")
gd=box(1100,415,220,60,"Google Drive","Drive API, OAuth (nur eigene Dateien)","ext")
ki=box(1100,490,220,70,"KI-Anbieter","Belegbild bzw. PDF-Seiten an OVHcloud, Mistral oder eigenen Anbieter · auch bei „Text neu“ · standardmäßig aus","ext")
group(1080,595,260,280,"GitHub","gh",True)
ga=box(1100,630,220,105,"GitHub Actions","Tests · pip-audit · Trivy · CodeQL bei jedem Push und täglich (Neubau mit Sicherheitsupdates) · Dependabot","gh")
gr=box(1100,755,220,85,"ghcr.io","Image rensda/slipsnap:latest","gh")

edge(pwa,uv,1,60/70,0,0.5)
text(248,128,90,32,"HTTPS :8443\neigene Domain",11,color="#333333",bg=True,align="center")
edge(bg,lan,1,10/130,0,0.5,[(1050,360),(1050,142.5)])
edge(bg,imap,1,40/130,0,0.5,[(1060,390),(1060,295)])
edge(bg,od,1,70/130,0,0.5,[(1070,420),(1070,370)])
edge(bg,gd,1,95/130,0,0.5)
edge(ocrw,ki,180/206,1,0,0.5,[(747,490),(1040,490),(1040,525)])
edge(bg,bk,1,123/130,0.5,0,[(1010,473),(1010,690),(942.5,690)])
edge(prep,av,0,0.5,0,0.5,[(330,415),(330,885)])
text(345,808,250,20,"Virenscan: Erfassen, E-Mail, Bestand (INSTREAM)",11,color="#333333")
edge(cr,data,110/660,1,0.5,0)
edge(cr,keys,297.5/660,1,0.5,0)
edge(ga,gr,0.5,1,0.5,0)
edge(gr,cont,0,0.5,1,535/575,[(1060,797.5),(1060,640)],dashed=True)
text(1100,845,220,22,"Update: Unraid holt das neue Image",11,color="#333333",align="center")

xml='<mxGraphModel dx="1400" dy="980" grid="1" gridSize="10" page="1" pageWidth="1360" pageHeight="970" math="0" shadow="0"><root><mxCell id="0"/><mxCell id="1" parent="0"/>'+"".join(cells)+'</root></mxGraphModel>'
open(os.path.join(out,"architektur.drawio"),"w").write('<mxfile host="drawio"><diagram id="slipsnap-architektur" name="Architektur">'+xml+'</diagram></mxfile>\n')
open(os.path.join(out,"architektur.svg"),"w").write(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"><rect width="{W}" height="{H}" fill="#ffffff"/>'+"\n".join(svg)+'</svg>\n')
