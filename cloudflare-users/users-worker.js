const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type,Authorization",
  "Access-Control-Max-Age": "86400"
};
const json = (data, status=200) => new Response(JSON.stringify(data), {
  status, headers: { ...cors, "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" }
});
const enc = new TextEncoder();
const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g,"-").replace(/\//g,"_").replace(/=+$/,"");
const randomToken = () => { const b=new Uint8Array(32); crypto.getRandomValues(b); return b64url(b); };
const hash = async (s) => b64url(await crypto.subtle.digest("SHA-256", enc.encode(s)));
const passwordHash = async (password, salt) => {
  const key=await crypto.subtle.importKey("raw",enc.encode(password),"PBKDF2",false,["deriveBits"]);
  const bits=await crypto.subtle.deriveBits({name:"PBKDF2",hash:"SHA-256",salt:enc.encode(salt),iterations:310000},key,256);
  return b64url(bits);
};
async function body(req){ try{return await req.json();}catch{return null;} }
async function userFor(req,env){
  const h=req.headers.get("Authorization")||"";
  if(!h.startsWith("Bearer "))return null;
  const tokenHash=await hash(h.slice(7));
  const row=await env.DB.prepare("SELECT users.id, users.username FROM sessions JOIN users ON users.id=sessions.user_id WHERE sessions.token_hash=? AND sessions.expires_at>?").bind(tokenHash,Date.now()).first();
  return row||null;
}
async function issueSession(user,env){
  const token=randomToken(), tokenHash=await hash(token), now=Date.now();
  await env.DB.prepare("INSERT INTO sessions(token_hash,user_id,expires_at,created_at) VALUES(?,?,?,?)").bind(tokenHash,user.id,now+30*24*60*60*1000,now).run();
  return token;
}
export default {
 async fetch(req,env){
  if(req.method==="OPTIONS")return new Response(null,{status:204,headers:cors});
  const url=new URL(req.url), path=url.pathname;
  try{
   if(path==="/health"&&req.method==="GET")return json({ok:true,service:"azan-users-auth"});
   if(path==="/register"&&req.method==="POST"){
    const b=await body(req); if(!b)return json({error:"بيانات غير صالحة"},400);
    const username=String(b.username||"").trim(), key=username.toLocaleLowerCase(), password=String(b.password||""), email=String(b.email||"").trim();
    if(username.length<3||username.length>24||! /^[\p{L}\p{N}_.-]+$/u.test(username))return json({error:"اسم المستخدم يجب أن يكون 3 إلى 24 حرفاً أو رقماً، ويسمح بـ . _ -"},400);
    if(password.length<8||password.length>128)return json({error:"كلمة المرور يجب ألا تقل عن 8 أحرف"},400);
    if(email && (email.length>254||!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)))return json({error:"البريد الإلكتروني غير صالح"},400);
    const id=crypto.randomUUID(), salt=randomToken(), passHash=await passwordHash(password,salt), now=Date.now();
    try{await env.DB.prepare("INSERT INTO users(id,username,username_key,email,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?,?)").bind(id,username,key,email||null,salt,passHash,now).run();}
    catch(e){return json({error:"اسم المستخدم مستخدم بالفعل"},409);}
    const token=await issueSession({id,username},env);
    return json({ok:true,token,user:{id,username}});
   }
   if(path==="/login"&&req.method==="POST"){
    const b=await body(req); if(!b)return json({error:"بيانات غير صالحة"},400);
    const key=String(b.username||"").trim().toLocaleLowerCase(), password=String(b.password||"");
    const u=await env.DB.prepare("SELECT id,username,password_salt,password_hash FROM users WHERE username_key=?").bind(key).first();
    if(!u)return json({error:"اسم المستخدم أو كلمة المرور غير صحيحة"},401);
    const candidate=await passwordHash(password,u.password_salt);
    if(candidate!==u.password_hash)return json({error:"اسم المستخدم أو كلمة المرور غير صحيحة"},401);
    const token=await issueSession(u,env);
    return json({ok:true,token,user:{id:u.id,username:u.username}});
   }
   if(path==="/logout"&&req.method==="POST"){
    const h=req.headers.get("Authorization")||"";
    if(h.startsWith("Bearer "))await env.DB.prepare("DELETE FROM sessions WHERE token_hash=?").bind(await hash(h.slice(7))).run();
    return json({ok:true});
   }
   if(path==="/me"&&req.method==="GET"){
    const u=await userFor(req,env); return u?json({ok:true,user:{id:u.id,username:u.username}}):json({error:"انتهت الجلسة"},401);
   }
   if(path==="/data"&&(req.method==="GET"||req.method==="PUT")){
    const u=await userFor(req,env); if(!u)return json({error:"يلزم تسجيل الدخول"},401);
    if(req.method==="GET"){
      const row=await env.DB.prepare("SELECT payload,updated_at FROM user_data WHERE user_id=?").bind(u.id).first();
      return json({ok:true,data:row?JSON.parse(row.payload):null,updated_at:row?.updated_at||null});
    }
    const b=await body(req); if(!b||typeof b.data!=="object"||b.data===null)return json({error:"بيانات المزامنة غير صالحة"},400);
    const payload=JSON.stringify(b.data);
    if(payload.length>300000)return json({error:"حجم بيانات المزامنة أكبر من المسموح"},413);
    const now=Date.now();
    await env.DB.prepare("INSERT INTO user_data(user_id,payload,updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at").bind(u.id,payload,now).run();
    return json({ok:true,updated_at:now});
   }
   return json({error:"المسار غير موجود"},404);
  }catch(e){return json({error:"حدث خطأ في الخادم"},500);}
 }
};