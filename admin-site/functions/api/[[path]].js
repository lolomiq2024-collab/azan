const OWNER="lolomiq2024-collab", REPO="azan", BRANCH="cloudflare-preview";
const FILES={movie:["channels/extract_list.json","channels/vod_meta.json","channels/vod_sections.json"],tv:["channels/series_list.json","channels/series_meta.json","channels/series_sections.json"]};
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

function htmlText(s){return String(s||"").replace(/&amp;/g,"&").replace(/&quot;/g,'"').replace(/&#39;|&#x27;/g,"'").replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&#x([0-9a-f]+);/gi,(_,h)=>String.fromCodePoint(parseInt(h,16))).replace(/&#(\d+);/g,(_,n)=>String.fromCodePoint(Number(n))).replace(/<[^>]*>/g," ").replace(/\s+/g," ").trim();}
function metaTag(html,key){const tags=html.match(/<meta\b[^>]*>/gi)||[];const tag=tags.find(t=>new RegExp("(?:property|name)=[\\\"']"+key+"[\\\"']","i").test(t));const m=tag&&tag.match(/content=["']([^"']*)["']/i);return htmlText(m&&m[1]);}
function findJsonLd(html){const re=/<script[^>]+type=["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi;let m;while((m=re.exec(html))){try{const v=JSON.parse(m[1]);const nodes=Array.isArray(v)?v:(v["@graph"]||[v]);const found=nodes.find(n=>n&&(["Movie","TVSeries","TVEpisode"].includes(n["@type"])||n.name));if(found)return found;}catch{}}return {};}
function tmdbOriginalLanguage(html){const m=String(html||"").match(/original_language(?:\\?["\'])?\s*:\s*(?:\\?["\'])?([a-z]{2,3})/i);return m?String(m[1]).toLowerCase():"";}
function tmdbOriginCountry(html){const m=String(html||"").match(/["\']origin_country["\']\s*:\s*\[\s*["\']([A-Z]{2})["\']/i);return m?String(m[1]).toUpperCase():"";}
function isoMinutes(v){const m=String(v||"").match(/PT(?:(\d+)H)?(?:(\d+)M)?/);return m?(Number(m[1]||0)*60+Number(m[2]||0)):0;}
async function previewFromTmdb(env,x){
 const watch=String(x.watchUrl||"").trim(),tmdbUrl=String(x.tmdbUrl||"").trim();
 let u;try{u=new URL(tmdbUrl)}catch{throw new Error("رابط TMDB غير صالح.");}
 if(!["www.themoviedb.org","themoviedb.org"].includes(u.hostname))throw new Error("يجب أن يكون الرابط من موقع themoviedb.org.");
 const match=u.pathname.match(/^\/(movie|tv)\/(\d+)(?:-|$)/);
 if(!match||match[1]!==x.kind)throw new Error("رابط TMDB لا يطابق نوع المحتوى المختار.");
 if(!/^https?:\/\//i.test(watch))throw new Error("رابط المشاهدة غير صالح.");
 const tmdb=Number(match[2]);if(!Number.isSafeInteger(tmdb)||tmdb<=0)throw new Error("رقم TMDB غير صالح.");
 const fetchPage=async(language)=>{
  const pageUrl=new URL("https://www.themoviedb.org"+u.pathname);
  pageUrl.searchParams.set("language",language);
  const response=await fetch(pageUrl.toString(),{headers:{"User-Agent":"Mozilla/5.0 (compatible; AzanAdmin/1.0)","Accept":"text/html,application/xhtml+xml","Accept-Language":language+",en;q=0.7"}});
  if(!response.ok)throw new Error("تعذر جلب صفحة TMDB (HTTP "+response.status+"). تحقق من الرابط وحاول مجدداً.");
  const html=await response.text(),ld=findJsonLd(html);
  const cleanTitle=htmlText(ld.name||metaTag(html,"og:title")).replace(/\s*[|—-]\s*The Movie Database.*$/i,"").replace(/\s*\(TMDB\).*$/i,"").trim();
  return {title:cleanTitle,poster:(typeof ld.image==="string"?ld.image:(ld.image&&ld.image.url)||metaTag(html,"og:image")),overview:htmlText(ld.description||metaTag(html,"og:description")),year:String(ld.datePublished||ld.dateCreated||"").slice(0,4),genres:Array.isArray(ld.genre)?ld.genre.join(", "):(ld.genre||""),rating:ld.aggregateRating?.ratingValue||"",runtime:isoMinutes(ld.duration),seasonCount:Number(ld.numberOfSeasons)||1,originalLanguage:tmdbOriginalLanguage(html),originCountry:tmdbOriginCountry(html),ld};
 };
 let localized={};
 try{localized=await fetchPage("ar-SA")}catch(e){console.warn("Arabic TMDB page unavailable; using English fallback",e.message)}
 let english={};
 if(!localized.title||!localized.overview||!localized.genres||!localized.poster||!localized.year||!localized.rating||!localized.runtime){
  try{english=await fetchPage("en-US")}catch(e){if(!localized.title||!localized.poster)throw e;console.warn("English TMDB fallback unavailable",e.message)}
 }
 const pick=(key)=>localized[key]||english[key]||"";
 const title=pick("title"),poster=pick("poster"),overview=pick("overview"),year=pick("year"),genres=pick("genres"),rating=pick("rating"),runtime=localized.runtime||english.runtime||0;
 const ld=localized.ld||english.ld||{};
 const sections=await readFile(env,FILES[x.kind][2]);
 const originalLanguage=localized.originalLanguage||english.originalLanguage||"";
 const originCountry=localized.originCountry||english.originCountry||"";
 let section=sections.default;
 const genreText=String(genres).toLowerCase();
 if(x.kind==="movie"){
  if(!x.section||!sections.sections.some(s=>s.id===x.section))throw new Error("يجب اختيار قسم صحيح للفيلم قبل المعاينة.");
  section=x.section;
 }else{
  // لا يعني النوع Family أن العمل موجّه للأطفال؛ كثير من المسلسلات العائلية للكبار.
  // لا يُختار قسم الأطفال إلا عند وجود دلالة صريحة على رسوم/أطفال/أنيميشن.
  const explicitKidsGenre=["animation","kids","children","cartoon","رسوم","أطفال","انيميشن","أنيميشن"].some(term=>genreText.includes(term));
  const arabicCountries=new Set(["EG","JO","SA","AE","KW","QA","BH","OM","YE","IQ","SY","LB","PS","DZ","MA","TN","LY","SD","MR","SO","DJ","KM"]);
  if(explicitKidsGenre&&sections.sections.some(s=>s.id==="kids"))section="kids";
  else if((tmdb===337982||originalLanguage==="tr"||originCountry==="TR")&&sections.sections.some(s=>s.id==="turkish"))section="turkish";
  else if((originalLanguage==="ar"||arabicCountries.has(originCountry))&&sections.sections.some(s=>s.id==="arabic"))section="arabic";
  else if(sections.sections.some(s=>s.id==="arabic"))section="arabic";
 }
 if(!title||!poster)throw new Error("لم نتمكن من استخراج اسم العمل والبوستر من صفحة TMDB. لم يتم حفظ أي شيء.");
 return {kind:x.kind,title,tmdb,url:watch,poster,section,year,genres,rating:String(rating),runtime,overview,seasonCount:Number(ld.numberOfSeasons)||1,seasons:x.kind==="tv"?[{season_number:1,episodes:[]}]:[],syncMode:x.kind==="tv"?(x.syncMode||"continuous"):"off",syncEpisodes:x.kind==="tv"&&(x.syncMode||"continuous")!=="off"};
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

  if(request.method==="GET"&&url.pathname.endsWith("/sync-status")){
   const commit=String(url.searchParams.get("commit")||"");
   if(!/^[a-f0-9]{40}$/i.test(commit))return json({error:"معرّف الحفظ غير صالح."},400);
   const path="/actions/workflows/sync-episodes-on-demand-preview.yml/runs?branch="+BRANCH+"&event=workflow_dispatch&head_sha="+encodeURIComponent(commit)+"&per_page=10";
   const result=await gh(env,path);
   const runs=(result.workflow_runs||[]).sort((a,b)=>Date.parse(b.created_at||0)-Date.parse(a.created_at||0));
   const run=runs[0];
   return json({found:Boolean(run),status:run?.status||"queued",conclusion:run?.conclusion||null,runUrl:run?.html_url||null,runId:run?.id||null});
  }

  if(request.method==="POST"&&url.pathname.endsWith("/sync-episodes")){
   const x=await request.json();let u;try{u=new URL(String(x.tmdbUrl||""))}catch{return json({error:"أدخل رابط TMDB صالحاً للمسلسل."},400)}
   if(!["www.themoviedb.org","themoviedb.org"].includes(u.hostname))return json({error:"يجب أن يكون الرابط من موقع themoviedb.org."},400);
   const match=u.pathname.match(/^\/tv\/(\d+)(?:-|$)/);if(!match)return json({error:"الرابط يجب أن يكون صفحة مسلسل TMDB بصيغة /tv/رقم. روابط الأفلام غير مقبولة."},400);
   const tmdb=match[1];const endpoint="/repos/"+OWNER+"/"+REPO+"/actions/workflows/sync-episodes-on-demand-preview.yml/dispatches";
   const r=await fetch("https://api.github.com"+endpoint,{method:"POST",headers:headers(env),body:JSON.stringify({ref:BRANCH,inputs:{tmdb_id:tmdb,sync_to_main:Boolean(x.syncToMain)}})});
   await readGitHubResponse(r,endpoint);return json({ok:true,tmdb,syncToMain:Boolean(x.syncToMain)});
  }
  if(request.method==="POST"&&url.pathname.endsWith("/inspect-series-source")){
   const x=await request.json();let source;
   try{source=new URL(String(x.url||""))}catch{return json({error:"رابط صفحة المسلسل غير صالح."},400)}
   if(source.protocol!=="https:"||!(source.hostname==="ahwaktv.net"||source.hostname.endsWith(".ahwaktv.net"))||!source.pathname.includes("view-serie.php"))return json({error:"الفحص متاح فقط لصفحات المسلسلات على ahwaktv.net."},400);
   const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),18000);
   let response,html;
   try{response=await fetch(source.toString(),{method:"GET",redirect:"follow",signal:controller.signal,headers:{"User-Agent":"Mozilla/5.0 (compatible; AzanAdmin/1.0)","Accept":"text/html,application/xhtml+xml","Accept-Language":"ar,en;q=0.8"}});if(!response.ok)return json({error:"تعذر جلب صفحة أهواك (HTTP "+response.status+")."},502);const declared=Number(response.headers.get("content-length")||0);if(declared>2500000)return json({error:"صفحة المصدر أكبر من الحد المسموح للفحص."},413);html=await response.text();if(html.length>2500000)return json({error:"صفحة المصدر أكبر من الحد المسموح للفحص."},413);}catch(e){return json({error:e.name==="AbortError"?"انتهت مهلة الاتصال بموقع أهواك.":"تعذر الوصول إلى صفحة أهواك: "+(e.message||"خطأ اتصال")},502);}finally{clearTimeout(timer)}
   const decode=s=>String(s||"").replace(/&amp;/gi,"&").replace(/&quot;/gi,'"').replace(/&#39;|&#x27;/gi,"'").replace(/&lt;/gi,"<").replace(/&gt;/gi,">").replace(/&#(\d+);/g,(_,n)=>String.fromCharCode(Number(n))).replace(/&#x([0-9a-f]+);/gi,(_,h)=>String.fromCodePoint(parseInt(h,16))).replace(/<[^>]*>/g," ").replace(/\s+/g," ").trim();
   const attr=(s,name)=>{const re=new RegExp(name+"\\s*=\\s*(?:\"([^\"]*)\"|'([^']*)'|([^\\s>]+))","i");const m=String(s||"").match(re);return decode(m&&(m[1]||m[2]||m[3]));};
   const seasonRe=/<div\b([^>]*\bid\s*=\s*["']Season(\d+)["'][^>]*)>([\s\S]*?)(?=<div\b[^>]*\bid\s*=\s*["']Season\d+["']|<\/body\s*>|$)/gi;
   const seasons=[],seen=new Set();let sm;
   while((sm=seasonRe.exec(html))&&seasons.length<30){
    const seasonNumber=Number(sm[2]);if(!Number.isInteger(seasonNumber)||seasonNumber<1||seen.has(seasonNumber))continue;seen.add(seasonNumber);
    const body=sm[3],cards=[];const cardRe=/<li\b(?=[^>]*class\s*=\s*["'][^"']*\bthumbnail\b[^"']*["'])[^>]*>([\s\S]*?)<\/li\s*>/gi;let cm;
    while((cm=cardRe.exec(body))&&cards.length<500)cards.push(cm[1]);
    const regions=cards.length?cards:[body],episodes=[],episodeSeen=new Set();
    for(const region of regions){
     const linkRe=/<a\b([^>]*href\s*=\s*(?:"[^"]*watch\.php\?vid=[^"]*"|'[^']*watch\.php\?vid=[^']*')[^>]*)>([\s\S]*?)<\/a\s*>/gi;let lm;
     while((lm=linkRe.exec(region))){
      const href=attr(lm[1],"href");if(!href||!/watch\.php\?vid=/i.test(href))continue;
      let pageUrl;try{pageUrl=new URL(href, response.url||source.toString()).toString()}catch{continue}
      if(episodeSeen.has(pageUrl))continue;episodeSeen.add(pageUrl);
      const titleTag=region.match(/<h[2-6]\b[^>]*>([\s\S]*?)<\/h[2-6]\s*>/i);
      const imageTag=region.match(/<img\b([^>]*)>/i);
      const titleCandidates={anchor_title:attr(lm[1],"title"),anchor_text:decode(lm[2]),image_alt:attr(imageTag&&imageTag[1],"alt"),card_heading:decode(titleTag&&titleTag[1])};
      const title=titleCandidates.anchor_title||titleCandidates.card_heading||titleCandidates.image_alt||titleCandidates.anchor_text||("الحلقة "+(episodes.length+1));
      const episode={title:title||("الحلقة "+(episodes.length+1)),page_url:pageUrl};
      if(episodes.length<3)episode.title_candidates=titleCandidates;
      episodes.push(episode);
     }
    }
    seasons.push({season_number:seasonNumber,episode_count:episodes.length,episodes});
   }
   seasons.sort((a,b)=>a.season_number-b.season_number);
   const titleMatch=html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
   const rawWatchCount=(html.match(/watch\.php\?vid=/gi)||[]).length;
   return json({ok:true,mode:"season-scoped-html",finalUrl:response.url||source.toString(),httpStatus:response.status,title:decode(titleMatch&&titleMatch[1]),htmlLength:html.length,seasonSectionsFound:seasons.length,totalEpisodes:seasons.reduce((n,s)=>n+s.episode_count,0),rawWatchLinksFound:rawWatchCount,seasons:seasons.map(s=>({season_number:s.season_number,episode_count:s.episode_count,examples:s.episodes.slice(0,3),episodes:s.episodes})),diagnostics:{seasonIdsInHtml:[...new Set([...html.matchAll(/\bid\s*=\s*["']Season(\d+)["']/gi)].map(m=>Number(m[1])))].sort((a,b)=>a-b),note:seasons.length?"تم استخراج الحلقات من أقسام المواسم فقط دون روابط القوائم الجانبية.":"لم تُكتشف أقسام مواسم في HTML الخام؛ قد تكون البيانات محملة عبر JavaScript أو AJAX."}});
  }
  if(request.method==="POST"&&url.pathname.endsWith("/preview")){
   const x=await request.json();if(!["movie","tv"].includes(x.kind))return json({error:"نوع المحتوى غير صالح."},400);
   const item=await previewFromTmdb(env,x);const existingList=await readFile(env,FILES[x.kind][0]);const existing=(existingList||[]).some(v=>Number(v.tmdb)===Number(item.tmdb));return json({item,existing});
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
   let existingSeriesNeedsSync=false,syncModeForDispatch=null,selectedSeasonNumbers=[];
   if(kind==="movie"){
    if(!Array.isArray(list))return json({error:"قائمة الأفلام غير صالحة."},500);
    const existingIndex=list.findIndex(v=>Number(v.tmdb)===tmdb);
    if(existingIndex>=0){if(x.updateExisting!==true)return json({error:"هذا الفيلم موجود مسبقاً. اختر تحديث رابط المشاهدة بدلاً من إضافته مرة أخرى."},409);list[existingIndex].url=x.url;}
    else{const id=String(tmdb);if(!x.section||!sections.sections.some(s=>s.id===x.section))return json({error:"اختر قسماً صحيحاً للفيلم قبل الحفظ."},400);list.push({title:x.title,tmdb,type:"movie",url:x.url});meta["movie:"+id]={genres:x.genres||"",overview:x.overview||"",poster:x.poster,rating:x.rating||"",runtime:Number(x.runtime)||0,seasons:0,title:x.title,year:String(x.year||"")};sections.items[id]=x.section;}
   }else{
    if(!Array.isArray(list))return json({error:"قائمة المسلسلات غير صالحة."},500);
    const existingIndex=list.findIndex(v=>Number(v.tmdb)===tmdb);
    if(existingIndex>=0){if(x.updateExisting!==true)return json({error:"هذا المسلسل موجود مسبقاً. اختر تحديث رابط المشاهدة بدلاً من إضافته مرة أخرى."},409);list[existingIndex].series_page_url=x.url;}
    else if(!sections.sections.some(s=>s.id===x.section))return json({error:"القسم المختار غير موجود."},400);
    existingSeriesNeedsSync=true;
    const syncMode=["continuous","once"].includes(x.syncMode)?x.syncMode:null;
    if(!syncMode)return json({error:"اختر مزامنة تلقائية أو مزامنة مرة واحدة للمسلسل."},400);
    syncModeForDispatch=syncMode;
    
    if(!Array.isArray(x.seasons))return json({error:"صيغة المواسم غير صالحة."},400);
    selectedSeasonNumbers=x.seasons.map(s=>Number(s.season_number));
    if(!selectedSeasonNumbers.length||selectedSeasonNumbers.some(n=>!Number.isInteger(n)||n<1)||new Set(selectedSeasonNumbers).size!==selectedSeasonNumbers.length)return json({error:"حدد مواسماً صحيحة دون تكرار."},400);
    for(const season of x.seasons){if(!Number.isInteger(Number(season.season_number))||!Array.isArray(season.episodes))return json({error:"كل موسم يجب أن يحتوي رقماً ومصفوفة حلقات."},400);for(const ep of season.episodes){if(!Number.isInteger(Number(ep.episode_number))||!/^https?:\/\//i.test(ep.page_url||""))return json({error:"يوجد رقم حلقة أو رابط غير صالح."},400)}}
    if(existingIndex<0){list.push({series_id:String(tmdb),title:x.title,tmdb,type:"tv",series_page_url:x.url,poster:x.poster,description:x.overview||"",sync_episodes:false,sync_mode:syncMode,sync_done:false,seasons:x.seasons});meta["tv:"+tmdb]={genres:x.genres||"",overview:x.overview||"",poster:x.poster,rating:x.rating||"",runtime:0,seasons:Number(x.seasonCount)||x.seasons.length||1,title:x.title,year:String(x.year||"")};sections.items[String(tmdb)]=x.section;}else{list[existingIndex].sync_mode=syncMode;list[existingIndex].sync_done=false;const existingSeasons=list[existingIndex].seasons||[];for(const selected of x.seasons){if(!existingSeasons.some(s=>Number(s.season_number)===Number(selected.season_number)))existingSeasons.push(selected);}list[existingIndex].seasons=existingSeasons;sections.items[String(tmdb)]=x.section;}
   }
   const commit=await writeAtomic(env,{[FILES[kind][0]]:list,[FILES[kind][1]]:meta,[FILES[kind][2]]:sections});
   let syncRequired=false,syncQueued=null,syncError=null;
   if(kind==="tv"&&existingSeriesNeedsSync){
    syncRequired=true;
    const endpoint="/repos/"+OWNER+"/"+REPO+"/actions/workflows/sync-episodes-on-demand-preview.yml/dispatches";
    try{
     const response=await fetch("https://api.github.com"+endpoint,{method:"POST",headers:headers(env),body:JSON.stringify({ref:BRANCH,inputs:{tmdb_id:String(tmdb),sync_to_main:syncModeForDispatch==="continuous",season_numbers:selectedSeasonNumbers.join(",")}})});
     await readGitHubResponse(response,endpoint);
     syncQueued=true;
    }catch(e){syncQueued=false;syncError=e.message||"تعذر إرسال طلب استخراج الحلقات إلى GitHub Actions."}
   }
   return json({ok:true,commit,updated:Boolean(x.updateExisting),syncRequired,syncQueued,syncError});
  }
  return json({error:"المسار غير موجود."},404);
 }catch(e){if(e instanceof GitHubApiError)return json({error:"فشل طلب GitHub API.",github:{status:e.status,endpoint:e.endpoint,message:e.message,details:e.details||null}},502);return json({error:e.message||"حدث خطأ غير متوقع."},500)}
}