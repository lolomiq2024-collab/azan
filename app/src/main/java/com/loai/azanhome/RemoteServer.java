package com.loai.azanhome;

import android.net.Uri;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

/** ريموت محلي خفيف بلا مكتبات خارجية، يعمل على Android 5 وما بعده. */
final class RemoteServer {
    interface Listener {
        void onRemoteCommand(String command, String value);
        void onRemoteFile(String name, String mime, byte[] data);
    }

    private static final int PORT = 8765;
    private static final int MAX_UPLOAD_BYTES = 100 * 1024 * 1024;
    private static final String PAGE = "<!doctype html><html lang='ar' dir='rtl'><head>"
            + "<meta name='viewport' content='width=device-width,initial-scale=1,user-scalable=no'>"
            + "<meta name='theme-color' content='#071225'><title>Azan Remote</title>"
            + "<style>"
            + "*{box-sizing:border-box}body{margin:0;background:#f7f7f7;color:#5b5b5b;font-family:Arial,sans-serif;user-select:none}"
            + ".wrap{max-width:520px;margin:auto;padding:22px 18px}.brand{text-align:center;font-size:21px;font-weight:bold;margin:2px 0 18px;color:#777}.sub{text-align:center;color:#999;font-size:12px;margin-top:-12px;margin-bottom:18px}"
            + ".top{display:flex;direction:ltr;justify-content:space-between;max-width:430px;margin:0 auto 30px}.circle,.key{border:0;background:#fff;color:#6b6b6b;box-shadow:0 3px 12px rgba(0,0,0,.09);transition:transform .1s,background .1s}.circle{width:92px;height:92px;border-radius:50%;font-size:38px;font-weight:300}.circle.home{font-size:42px}.circle.menu{font-size:34px}.circle:active,.key:active{transform:scale(.94);background:#eee}"
            + ".dpad{position:relative;width:330px;height:330px;border-radius:50%;background:#fff;box-shadow:0 4px 16px rgba(0,0,0,.1);margin:0 auto 42px}.key{position:absolute;width:92px;height:92px;border-radius:50%;font-size:42px}.key.up{top:18px;left:119px}.key.left{top:119px;left:18px}.key.right{top:119px;right:18px}.key.down{bottom:18px;left:119px}.ok{position:absolute;top:105px;left:105px;width:120px;height:120px;border:0;border-radius:50%;background:#f0f0f0;color:#666;font-size:27px;font-weight:bold;box-shadow:inset 0 1px 4px rgba(0,0,0,.03)}.ok:active{background:#ddd;transform:scale(.95)}"
            + ".bottom{display:flex;direction:ltr;align-items:center;justify-content:space-between;max-width:430px;margin:0 auto 18px}.vol{width:285px;height:76px;border-radius:40px;font-size:22px;display:flex;align-items:center;justify-content:space-around}.num{width:82px;height:82px;border-radius:50%;font-size:24px}.touch{height:95px;border:2px solid #e2e2e2;background:#fff;border-radius:22px;margin:14px auto;display:flex;align-items:center;justify-content:center;color:#999;font-size:13px;touch-action:none;box-shadow:0 3px 12px rgba(0,0,0,.06)}.row{display:flex;gap:8px;margin:8px 0}.row .btn{flex:1}.btn{border:0;border-radius:14px;background:#fff;color:#666;min-height:48px;font-size:16px;box-shadow:0 3px 10px rgba(0,0,0,.08)}.input{width:100%;border:1px solid #ddd;background:#fff;color:#333;border-radius:12px;padding:14px;font-size:17px;direction:rtl}.hint{color:#999;font-size:12px;text-align:center;margin-top:14px}"
            + "</style></head><body><div class='wrap'><div class='brand'>Azan Home Remote</div>"
            + "<div class='sub'>الهاتف والشاشة على شبكة Wi‑Fi واحدة</div>"
            + "<div class='top'><button class='circle' data-c='back' aria-label='رجوع'>↶</button><button class='circle home' data-c='home' aria-label='الرئيسية'>⌂</button><button class='circle menu' data-c='menu' aria-label='القائمة'>☰</button></div>"
            + "<div class='dpad'><button class='key up' data-c='up'>⌃</button><button class='key left' data-c='left'>‹</button><button class='ok' data-c='ok'>OK</button><button class='key right' data-c='right'>›</button><button class='key down' data-c='down'>⌄</button></div>"
            + "<div class='bottom'><button class='key vol' data-c='volup'>＋ <b>VOL</b> －</button><button class='key num' data-c='num'>123</button></div>"
            + "<div id='touch' class='touch'>ماوس باد: اسحب للتنقل واضغط للموافقة</div>"
            + "<div class='row'><button class='btn' data-c='seekback'>−10 ثوانٍ</button><button class='btn' data-c='play'>تشغيل / إيقاف</button><button class='btn' data-c='seekforward'>+10 ثوانٍ</button></div>"
            + "<input id='text' class='input' placeholder='اكتب نصاً لإرساله إلى الشاشة' autocomplete='off'>"
            + "<div class='row'><button id='send' class='btn'>إرسال النص</button><button id='paste' class='btn'>لصق من الهاتف</button></div>"
            + "<input id='file' class='input' type='file' style='margin-top:10px'><div class='row'><button id='upload' class='btn'>إرسال وفتح الملف</button></div><div id='status' class='hint'></div>"
            + "<script>function cmd(c,v){var x=new XMLHttpRequest();x.open('GET','/cmd?c='+encodeURIComponent(c)+(v?'&v='+encodeURIComponent(v):''),true);x.send();}"
            + "document.querySelectorAll('[data-c]').forEach(function(b){b.onclick=function(){cmd(b.getAttribute('data-c'));}});"
            + "document.getElementById('send').onclick=function(){cmd('text',document.getElementById('text').value)};"
            + "document.getElementById('paste').onclick=function(){if(navigator.clipboard){navigator.clipboard.readText().then(function(t){document.getElementById('text').value=t;cmd('text',t);});}else{alert('اكتب النص ثم اضغط إرسال');}};"
            + "document.getElementById('upload').onclick=function(){var f=document.getElementById('file').files[0],s=document.getElementById('status');if(!f){s.textContent='اختر ملفاً أولاً';return;}if(f.size>104857600){s.textContent='الحد الأقصى 100 MB';return;}var x=new XMLHttpRequest();x.open('POST','/upload',true);x.onload=function(){s.textContent=x.status==200?'تم الإرسال وفتح الملف على الشاشة':'فشل الإرسال';};x.onerror=function(){s.textContent='تعذر الاتصال بالشاشة';};s.textContent='جارٍ الرفع…';var d=new FormData();d.append('file',f,f.name);x.send(d);};"
            + "var t=document.getElementById('touch'),sx=0,sy=0,lx=0,ly=0,down=false,moved=false;t.addEventListener('touchstart',function(e){var p=e.touches[0];sx=lx=p.clientX;sy=ly=p.clientY;down=true;moved=false;e.preventDefault();},{passive:false});"
            + "t.addEventListener('touchmove',function(e){if(!down)return;var p=e.touches[0],dx=p.clientX-lx,dy=p.clientY-ly;if(Math.abs(dx)+Math.abs(dy)>1){cmd('mouse',dx*2+','+dy*2);lx=p.clientX;ly=p.clientY;moved=true;}e.preventDefault();},{passive:false});"
            + "t.addEventListener('touchend',function(e){if(!down)return;down=false;if(!moved&&Math.max(Math.abs(e.changedTouches[0].clientX-sx),Math.abs(e.changedTouches[0].clientY-sy))<25)cmd('ok');e.preventDefault();},{passive:false});</script></body></html>";

    private final Listener listener;
    private volatile boolean running;
    private ServerSocket server;
    private Thread thread;

    RemoteServer(Listener listener) { this.listener = listener; }

    void start() {
        if (running) return;
        running = true;
        thread = new Thread(new Runnable() {
            @Override public void run() {
                try {
                    server = new ServerSocket(PORT);
                    while (running) {
                        final Socket socket = server.accept();
                        new Thread(new Runnable() {
                            @Override public void run() { handle(socket); }
                        }, "remote-client").start();
                    }
                } catch (Throwable ignored) {
                } finally { running = false; }
            }
        }, "remote-server");
        thread.start();
    }

    void stop() {
        running = false;
        try { if (server != null) server.close(); } catch (Throwable ignored) {}
        server = null;
    }

    String url() {
        String ip = "127.0.0.1";
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                for (java.net.InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (!a.isLoopbackAddress() && a instanceof Inet4Address) {
                        ip = a.getHostAddress();
                        if (ip.startsWith("192.168.") || ip.startsWith("10.") || ip.startsWith("172.")) return "http://" + ip + ":" + PORT;
                    }
                }
            }
        } catch (Throwable ignored) {}
        return "http://" + ip + ":" + PORT;
    }

    private void handle(Socket socket) {
        try {
            socket.setSoTimeout(10000);
            InputStream input = socket.getInputStream();
            BufferedReader r = new BufferedReader(new InputStreamReader(input, "UTF-8"));
            String line = r.readLine();
            if (line == null) return;
            String[] p = line.split(" ");
            String target = p.length > 1 ? p[1] : "/";
            Map<String, String> headers = new HashMap<>();
            String h;
            while ((h = r.readLine()) != null && h.length() > 0) {
                int colon = h.indexOf(':');
                if (colon > 0) headers.put(h.substring(0, colon).trim().toLowerCase(), h.substring(colon + 1).trim());
            }
            Uri uri = Uri.parse(target);
            String path = uri.getPath();
            if ("/cmd".equals(path)) {
                String command = uri.getQueryParameter("c");
                String value = uri.getQueryParameter("v");
                if (command != null && listener != null) listener.onRemoteCommand(command, value == null ? "" : value);
                write(socket, "text/plain; charset=utf-8", "ok");
            } else if ("/upload".equals(path) && "POST".equalsIgnoreCase(p[0])) {
                int length;
                try { length = Integer.parseInt(headers.get("content-length")); } catch (Throwable e) { length = -1; }
                String contentType = headers.get("content-type");
                if (length <= 0 || length > MAX_UPLOAD_BYTES || contentType == null || !contentType.contains("boundary=")) {
                    write(socket, "text/plain; charset=utf-8", "invalid upload");
                    return;
                }
                byte[] body = readBody(input, length);
                String boundary = contentType.substring(contentType.indexOf("boundary=") + 9).trim();
                if (boundary.startsWith("\"")) boundary = boundary.substring(1, boundary.length() - 1);
                String text = new String(body, "ISO-8859-1");
                int headEnd = text.indexOf("\r\n\r\n");
                int fileEnd = text.lastIndexOf("\r\n--" + boundary);
                String disposition = headEnd > 0 ? text.substring(0, headEnd) : "";
                int nameAt = disposition.indexOf("filename=\"");
                int quoteEnd = nameAt >= 0 ? disposition.indexOf('"', nameAt + 10) : -1;
                String name = nameAt >= 0 && quoteEnd > nameAt ? disposition.substring(nameAt + 10, quoteEnd) : "upload.bin";
                String mime = "application/octet-stream";
                for (String lineHeader : disposition.split("\\r\\n")) if (lineHeader.toLowerCase().startsWith("content-type:")) mime = lineHeader.substring(13).trim();
                if (headEnd < 0 || fileEnd <= headEnd) {
                    write(socket, "text/plain; charset=utf-8", "invalid multipart");
                    return;
                }
                byte[] file = new byte[fileEnd - headEnd - 4];
                System.arraycopy(body, headEnd + 4, file, 0, file.length);
                if (listener != null) listener.onRemoteFile(name, mime, file);
                write(socket, "text/plain; charset=utf-8", "ok");
            } else {
                write(socket, "text/html; charset=utf-8", PAGE);
            }
        } catch (Throwable ignored) {
        } finally { try { socket.close(); } catch (Throwable ignored) {} }
    }

    private byte[] readBody(InputStream in, int length) throws Exception {
        byte[] out = new byte[length];
        int at = 0;
        while (at < length) {
            int n = in.read(out, at, length - at);
            if (n < 0) throw new java.io.EOFException();
            at += n;
        }
        return out;
    }

    private void write(Socket socket, String type, String body) throws Exception {
        byte[] data = body.getBytes("UTF-8");
        OutputStream out = socket.getOutputStream();
        String h = "HTTP/1.1 200 OK\r\nContent-Type: " + type + "\r\nContent-Length: " + data.length
                + "\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n";
        out.write(h.getBytes("UTF-8")); out.write(data); out.flush();
    }
}
