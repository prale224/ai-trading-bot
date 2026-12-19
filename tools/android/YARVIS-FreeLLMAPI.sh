#!/data/data/com.termux/files/usr/bin/bash
set -eu
umask 077
cd "$HOME"
dir="$HOME/yarvis-freellmapi"
sha=c26072b62cd13fe3f4b2322f119f8d241247c287
if [ -z "${TERMUX_VERSION:-}" ] && [ ! -x /data/data/com.termux/files/usr/bin/pkg ]; then echo "Otvori kroz Termux."; exit 1; fi
pkg update -y
pkg install -y nodejs-lts git
node -e 'require("node:sqlite")'
if [ ! -d "$dir" ]; then
  git clone --no-checkout https://github.com/tashfeenahmed/freellmapi.git "$dir"
  git -C "$dir" checkout --detach "$sha"
fi
cd "$dir"
test "$(git rev-parse HEAD)" = "$sha" || { echo "Verzija se razlikuje. Zaustavljeno."; exit 1; }
npm install --no-audit --no-fund
cat > "$HOME/yarvis-ai.mjs" <<'NODE'
import {readFileSync} from "node:fs";
import {createInterface} from "node:readline/promises";
const key=readFileSync(3,"utf8").trim();
if(!key.startsWith("freellmapi-")) { console.error("Potreban je objedinjeni FreeLLMAPI ključ."); process.exit(1); }
const chat=createInterface({input:process.stdin,output:process.stdout});
const system={role:"system",content:"Odgovaraj kratko na srpskom latinicom. Pomažeš oko YARVIS Python simulacija. Strategije su samo PAPER. XRP i XPR su zaštićeni. Nemaš alate, tržišne podatke, pristup nalozima ni datotekama. Ne tvrdi da izvršavaš radnje. Razlikuj pretpostavke od rezultata."};
let history=[];
console.log("YARVIS • lokalni klijent. Tekst i poslednjih 6 razmena šalju se AI provajderu. Bez tajni i privatnih podataka. /novo briše kontekst, /kraj završava.");
for (;;) {
 const text=(await chat.question("Ti > ").catch(() => "/kraj")).trim();
 if(text==="/kraj")break;
 if(text==="/novo"){history=[];continue;}
 if(!text)continue;
 if(text.length>8000||/PRIVATE KEY|freellmapi-|sk-[a-z0-9_-]{12}|api[_ -]?key\s*[:=]|bearer\s/i.test(text)){console.log("Skrati tekst ili ukloni tajne.");continue;}
 const user={role:"user",content:text};
 try{
  const r=await fetch("http://127.0.0.1:3001/v1/chat/completions",{method:"POST",redirect:"error",signal:AbortSignal.timeout(90000),headers:{"Content-Type":"application/json",Authorization:"Bearer "+key},body:JSON.stringify({model:"auto",messages:[system,...history,user],stream:false,max_tokens:1200})});
  if(!r.ok){console.log("HTTP",r.status,"Proveri ključ, provajdera i kvotu u panelu.");continue;}
  const data=await r.json();
  const answer=data.choices?.[0]?.message?.content;
  if(typeof answer!=="string"||!answer.trim())throw Error();
  console.log("AI > "+answer.replace(/[\x00-\x09\x0b-\x1f\x7f-\x9f]/g,""));
  history=[...history,user,{role:"assistant",content:answer}].slice(-12);
 }catch{console.log("Nema odgovora. Proveri da li FreeLLMAPI radi.");}
}
chat.close();
NODE
cat > "$HOME/yarvis-chat" <<'CHAT'
set -eu
read -rsp 'Objedinjeni ključ iz FreeLLMAPI → Keys (unos je skriven): ' token
echo
node "$HOME/yarvis-ai.mjs" 3<<<"$token"
CHAT
cat > "$HOME/yarvis-start" <<'START'
set -eu
cd "$HOME/yarvis-freellmapi"
echo "U Chrome otvori http://localhost:5173 i dodaj besplatan AI ključ u Keys. Za razgovor koristi Playground ili u drugoj Termux sesiji pokreni bash ~/yarvis-chat."
HOST=127.0.0.1 PORT=3001 npm run dev
START
exec bash "$HOME/yarvis-start"
