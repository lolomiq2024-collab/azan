const OWNER="lolomiq2024-collab", REPO="azan", BRANCH="cloudflare-preview";
const FILES={movie:["channels/extract_list.json","channels/vod_meta.json","channels/vod_sections.json"],tv:["channels/series_list.json","channels/series_meta.json","channels/series_sections.json"]};
const SYNC_APPROVED_IDS=new Set(["302063","300388","322280","309328","330784","309165","307825","336153","299984","76456","340693","340591","337372","344149","278272","311859"]);
const headers=env=>({"Authorization":"Bearer "+env.GITHUB_TOKEN,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":"azan-admin-panel/1.0","Content-Type":"application/json"});
class GitHubApiError extends Error{constructor(status,endpoint,message,details={}){super(message||"GitHub API error "+status);this.name="GitHubApiError";this.status=status;this.endpoint=endpoint;this.details=details;}}
function githubErrorDetails(r,body,rawText){return {documentationUrl:body.documentation_url||null,errors:Array.isArray(body.errors)?body.errors.slice(0,5).map(e=>typeof e==="string"?e:{resource:e.resource||null,field:e.field||null,code:e.code||null,message:e.message||null}):null,requestId:r.headers.get("X-GitHub-Request-Id"),date:r.headers.get("Date"),retryAfter:r.headers.get("Retry-After"),contentType:r.headers.get("Content-Type"),server:r.headers.get("Server"),via:r.headers.get("Via"),cfRay:r.headers.get("CF-Ray"),xCache:r.headers.get("X-Cache"),bodyPreview:rawText&&!Object.keys(body).length?rawText.slice(0,1200):null,rateLimit:{limit:r.headers.get("X-RateLimit-Limit"),remaining:r.headers.get("X-RateLimit-Remaining"),used:r.headers.get("X-RateLimit-Used"),reset:r.headers.get("X-RateLimit-Reset"),resource:r.headers.get("X-RateLimit-Resource")}};}
async function readGitHubResponse(r,endpoint){const rawText=await r.text();let body={};try{body=rawText?JSON.parse(rawText):{}}catch{}if(!r.ok)throw new GitHubApiError(r.status,endpoint,body.message||"GitHub API error "+r.status,githubErrorDetails(r,body,rawText));return body}
async function githubIdentity(env){const endpoint="/user";const r=await fetch("https://api.github.com/user",{headers:headers(env)});const body=await readGitHubResponse(r,endpoint);return {login:body.login||null};}
async function gh(env,path,options={}){const endpoint="/repos/"+OWNER+"/"+REPO+path;const r=await fetch("https://api.github.com"+endpoint,{...options,headers:{...headers(env),...(options.headers||{})}});try{return await readGitHubResponse(r,endpoint)}catch(e){if(e instanceof GitHubApiError)console.error("GitHub API failure",{status:e.status,endpoint,message:e.message,requestId:e.details?.requestId,contentType:e.details?.contentType,server:e.details?.server,via:e.details?.via});throw e}}
function decode64(s){const bin=atob(s.replace(/\n/g,""));const bytes=Uint8Array.from(bin,c=>c.charCodeAt(0));return new TextDecoder().decode(bytes)}
async function readFile(env,path){const ref=await gh(env,"/git/ref/heads/"+BRANCH);const commit=await gh(env,"/git/commits/"+ref.object.sha);const tree=await gh(env,"/git/trees/"+commit.tree.sha+"?recursive=1");if(tree.truncated)throw new Error("GitHub repository tree response was truncated; cannot safely read "+path);const item=(tree.tree||[]).find(x=>x.path===path&&x.type==="blob");if(!item)throw new Error("File not found in branch "+BRANCH+": "+path);const blob=await gh(env,"/git/blobs/"+item.sha);if(blob.encoding!=="base64"||!blob.content)throw new Error("Unsupported GitHub blob encoding for "+path);return JSON.parse(decode64(blob.content))}
async function writeAtomic(env,updates){
 const ref=await gh(env,"/git/ref/heads/"+BRANCH);const parent=ref.object.sha;
 const commit=await gh(env,"/git/commits/"+parent);const baseTree=commit.tree.sha;
 const entries=[];
 for(const [path,value] of Object.entries(updates)){const blob=await gh(env,"/git/blobs",{method:"POST",body:JSON.stringify({content:JSON.stringify(value,null,2)+"\n",encoding:"utf-8"})});entries.push({path,mode:"100644",type:"blob",sha:blob.sha})}
 const tree=await gh(env,"/git/trees",{method:"POST",body:JSON.stringify({base_tree:baseTree,tree:entries})});
 const next=await gh(env,"/git/commits",{method:"POST",body:JSON.stringify({message:"Add content through admin panel",tree:tree.sha,parents:[parent]})});
 await gh(env,"/git/refs/heads/"+BRANCH,{method:"PATCH",body:JSON.stringify({sha:next.sha,force:false})});
 return next.sha;
}
function json(data,status=200){return new Response(JSON.stringify(data),{status,headers:{"Content-Type":"application/json; charset=utf-8","Cache-Control":"no-store"}})}
export async function onRequest({request,env}){
 if(request.method==="OPTIONS")return new Response(null,{status:204});
 if(!env.ADMIN_PASSWORD||!env.GITHUB_TOKEN)return json({error:"الخدمة غير مكتملة الإعداد في Cloudflare."},503);
 const auth=request.headers.get("Authorization")||"";
 if(auth!=="Bearer "+env.ADMIN_PASSWORD)return json({error:"كلمة المرور غير صحيحة أو انتهت الجلسة."},401);
 try{
  const url=new URL(request.url);
  if(request.method==="GET"&&url.pathname.endsWith("/diagnostics")){
   const checks=[];
   const runCheck=async(label,path)=>{try{const result=await gh(env,path);checks.push({label,ok:true,detail:result.full_name||result.ref||result.object?.sha||result.sha||"تمت الاستجابة بنجاح"});}catch(e){checks.push({label,ok:false,status:e.status||null,endpoint:e.endpoint||path,message:e.message||"فشل غير معروف",details:e.details||null});}};
   try{const identity=await githubIdentity(env);checks.push({label:"التحقق من هوية Token",ok:true,detail:identity.login?"تم التعرف على الحساب @"+identity.login:"تم التعرف على Token"});}catch(e){checks.push({label:"التحقق من هوية Token",ok:false,status:e.status||null,endpoint:e.endpoint||"/user",message:e.message||"فشل غير معروف",details:e.details||null});}
   await runCheck("قراءة بيانات المستودع","");
   await runCheck("قراءة مرجع الفرع","/git/ref/heads/"+BRANCH);
   return json({tokenConfigured:Boolean(env.GITHUB_TOKEN),checks});
  }
  if(request.method==="GET"&&url.pathname.endsWith("/data")){
   const kind=url.searchParams.get("type");if(!FILES[kind])return json({error:"نوع محتوى غير صالح."},400);
   const [list,meta,sections]=await Promise.all(FILES[kind].map(p=>readFile(env,p)));
   return json({list,meta,sections});
  }
  if(request.method==="POST"&&url.pathname.endsWith("/save")){
   const x=await request.json();const kind=x.kind;if(!FILES[kind])return json({error:"نوع محتوى غير صالح."},400);
   const tmdb=Number(x.tmdb);if(!Number.isSafeInteger(tmdb)||tmdb<=0||!x.title||!x.poster||!x.url)return json({error:"أكمل الاسم ورقم TMDB والروابط المطلوبة."},400);
   const [list,meta,sections]=await Promise.all(FILES[kind].map(p=>readFile(env,p)));
   if(kind==="movie"){
    if(!Array.isArray(list)||list.some(v=>Number(v.tmdb)===tmdb))return json({error:"هذا الفيلم موجود مسبقاً في قائمة الأفلام."},409);
    const id=String(tmdb);if(!sections.sections.some(s=>s.id===x.section))return json({error:"القسم المختار غير موجود."},400);
    list.push({title:x.title,tmdb,type:"movie",url:x.url});
    meta["movie:"+id]={genres:x.genres||"",overview:x.overview||"",poster:x.poster,rating:x.rating||"",runtime:Number(x.runtime)||0,seasons:0,title:x.title,year:String(x.year||"")};
    sections.items[id]=x.section;
   }else{
    if(!Array.isArray(list)||list.some(v=>Number(v.tmdb)===tmdb))return json({error:"هذا المسلسل موجود مسبقاً في قائمة المسلسلات."},409);
    if(!sections.sections.some(s=>s.id===x.section))return json({error:"القسم المختار غير موجود."},400);
    if(Boolean(x.syncEpisodes)&&!SYNC_APPROVED_IDS.has(String(tmdb)))return json({error:"المزامنة التلقائية متاحة حالياً للمسلسلات التي يدعمها مستخرج الحلقات فقط. أوقف خيار المزامنة لحفظ المسلسل دون مزامنة، أو أضف دعمه للمستخرج أولاً."},400);
    if(!Array.isArray(x.seasons))return json({error:"صيغة المواسم غير صالحة."},400);
    for(const season of x.seasons){if(!Number.isInteger(Number(season.season_number))||!Array.isArray(season.episodes))return json({error:"كل موسم يجب أن يحتوي رقماً ومصفوفة حلقات."},400);for(const ep of season.episodes){if(!Number.isInteger(Number(ep.episode_number))||!/^https?:\/\//i.test(ep.page_url||""))return json({error:"يوجد رقم حلقة أو رابط غير صالح."},400)}}
    list.push({series_id:String(tmdb),title:x.title,tmdb,type:"tv",series_page_url:x.url,poster:x.poster,description:x.overview||"",sync_episodes:Boolean(x.syncEpisodes),seasons:x.seasons});
    meta["tv:"+tmdb]={genres:x.genres||"",overview:x.overview||"",poster:x.poster,rating:x.rating||"",runtime:0,seasons:Number(x.seasonCount)||x.seasons.length||1,title:x.title,year:String(x.year||"")};
    sections.items[String(tmdb)]=x.section;
   }
   const commit=await writeAtomic(env,{[FILES[kind][0]]:list,[FILES[kind][1]]:meta,[FILES[kind][2]]:sections});
   return json({ok:true,commit});
  }
  return json({error:"المسار غير موجود."},404);
 }catch(e){if(e instanceof GitHubApiError)return json({error:"فشل طلب GitHub API.",github:{status:e.status,endpoint:e.endpoint,message:e.message,details:e.details||null}},502);return json({error:e.message||"حدث خطأ غير متوقع."},500)}
}