package com.loai.azanhome;

import android.net.Uri;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

/** ريموت محلي خفيف بلا مكتبات خارجية، يعمل على Android 5 وما بعده. */
final class RemoteServer {
    interface Listener {
        void onRemoteCommand(String command, String value);
    }

    private static final int PORT = 8765;
    private static final String PAGE = "<!doctype html><html lang='ar' dir='rtl'><head>"
            + "<meta name='viewport' content='width=device-width,initial-scale=1,user-scalable=no'>"
            + "<meta name='theme-color' content='#071225'><title>Azan Remote</title>"
            + "<style>" 
            + "*{box-sizing:border-box}body{margin:0;background:#071225;color:#eef5ff;font-family:Arial,sans-serif;user-select:none}"
            + ".wrap{max-width:520px;margin:auto;padding:18px}.brand{font-size:24px;font-weight:bold;margin:4px 0 18px}.sub{color:#8fa8c8;font-size:13px;margin-top:-12px;margin-bottom:16px}"
            + ".pad{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;max-width:330px;margin:0 auto 14px}.btn{border:0;border-radius:14px;background:#142a49;color:#fff;min-height:58px;font-size:24px;box-shadow:0 3px 0 #09182c}.btn:active{background:#2b5a8d;transform:translateY(2px)}"
            + ".wide{font-size:16px;min-height:48px}.touch{height:175px;border:2px solid #244b76;background:#0c1d35;border-radius:18px;margin:12px 0;display:flex;align-items:center;justify-content:center;color:#6f8dad;font-size:14px;touch-action:none}.row{display:flex;gap:8px;margin:8px 0}.row .btn{flex:1}.input{width:100%;border:1px solid #31577f;background:#102542;color:#fff;border-radius:12px;padding:14px;font-size:18px;direction:rtl}.hint{color:#7592b5;font-size:12px;text-align:center;margin-top:14px}"
            + "</style></head><body><div class='wrap'><div class='brand'>Azan Home Remote</div>"
            + "<div class='sub'>تحكم محلي آمن داخل الشبكة نفسها</div>"
            + "<div class='pad'><button class='btn' data-c='up'>▲</button><button class='btn wide' data-c='menu'>القائمة</button><button class='btn' data-c='back'>رجوع</button>"
            + "<button class='btn' data-c='left'>◀</button><button class='btn' data-c='ok'>موافق</button><button class='btn' data-c='right'>▶</button>"
            + "<button class='btn' data-c='down'>▼</button><button class='btn wide' data-c='play'>تشغيل/إيقاف</button><button class='btn wide' data-c='home'>الرئيسية</button></div>"
            + "<div id='touch' class='touch'>ماوس باد: اسحب للتنقل واضغط للموافقة</div>"
            + "<div class='row'><button class='btn wide' data-c='seekback'>-10 ثوانٍ</button><button class='btn wide' data-c='seekforward'>+10 ثوانٍ</button></div>"
            + "<input id='text' class='input' placeholder='اكتب نصاً لإرساله إلى الشاشة' autocomplete='off'>"
            + "<div class='row'><button id='send' class='btn wide'>إرسال النص</button><button id='paste' class='btn wide'>لصق من الهاتف</button></div>"
            + "<div class='hint'>الهاتف والشاشة يجب أن يكونا على شبكة Wi‑Fi واحدة</div></div>"
            + "<script>function cmd(c,v){var x=new XMLHttpRequest();x.open('GET','/cmd?c='+encodeURIComponent(c)+(v?'&v='+encodeURIComponent(v):''),true);x.send();}"
            + "document.querySelectorAll('[data-c]').forEach(function(b){b.onclick=function(){cmd(b.getAttribute('data-c'));}});"
            + "document.getElementById('send').onclick=function(){cmd('text',document.getElementById('text').value)};"
            + "document.getElementById('paste').onclick=function(){if(navigator.clipboard){navigator.clipboard.readText().then(function(t){document.getElementById('text').value=t;cmd('text',t);});}else{alert('اكتب النص ثم اضغط إرسال');}};"
            + "var t=document.getElementById('touch'),sx=0,sy=0,down=false;t.addEventListener('touchstart',function(e){var p=e.touches[0];sx=p.clientX;sy=p.clientY;down=true;e.preventDefault();},{passive:false});"
            + "t.addEventListener('touchend',function(e){if(!down)return;down=false;var p=e.changedTouches[0],dx=p.clientX-sx,dy=p.clientY-sy;if(Math.max(Math.abs(dx),Math.abs(dy))<25)cmd('ok');else if(Math.abs(dx)>Math.abs(dy))cmd(dx>0?'right':'left');else cmd(dy>0?'down':'up');e.preventDefault();},{passive:false});</script></body></html>";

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
            socket.setSoTimeout(5000);
            BufferedReader r = new BufferedReader(new InputStreamReader(socket.getInputStream(), "UTF-8"));
            String line = r.readLine();
            if (line == null) return;
            String[] p = line.split(" ");
            String target = p.length > 1 ? p[1] : "/";
            Uri uri = Uri.parse(target);
            String path = uri.getPath();
            if ("/cmd".equals(path)) {
                String command = uri.getQueryParameter("c");
                String value = uri.getQueryParameter("v");
                if (command != null && listener != null) listener.onRemoteCommand(command, value == null ? "" : value);
                write(socket, "text/plain; charset=utf-8", "ok");
            } else {
                write(socket, "text/html; charset=utf-8", PAGE);
            }
        } catch (Throwable ignored) {
        } finally { try { socket.close(); } catch (Throwable ignored) {} }
    }

    private void write(Socket socket, String type, String body) throws Exception {
        byte[] data = body.getBytes("UTF-8");
        OutputStream out = socket.getOutputStream();
        String h = "HTTP/1.1 200 OK\r\nContent-Type: " + type + "\r\nContent-Length: " + data.length
                + "\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n";
        out.write(h.getBytes("UTF-8")); out.write(data); out.flush();
    }
}
