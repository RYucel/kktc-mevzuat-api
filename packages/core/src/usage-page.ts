/** /kullanim: how to ask, how to read an answer, what the system does not know. For readers, not developers. */

const STYLE = `
:root{--bg:#fbfbf9;--fg:#1d1f21;--muted:#5f6367;--line:#e3e3df;--card:#fff;--accent:#0a7a55;--high:#0f5a2a;--mid:#7a5200;--low:#8f1d18}
@media (prefers-color-scheme:dark){:root{--bg:#141516;--fg:#e6e6e3;--muted:#a3a7ab;--line:#2c2e30;--card:#1c1d1f;--accent:#5fd3a6;--high:#a6e9bd;--mid:#f0c878;--low:#ffb4ae}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.65 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:680px;margin:0 auto;padding:2rem 16px 4rem}
a{color:var(--accent)}
h1{font-size:1.6rem;line-height:1.25;margin:.2rem 0 .6rem}
h2{font-size:1.15rem;line-height:1.35;margin:2.2rem 0 .5rem}
p,ul,ol,dl{margin:.6rem 0}
li{margin:.35rem 0}
.muted{color:var(--muted);font-size:.92rem}
.note{border:1px solid var(--line);background:var(--card);border-radius:10px;padding:.8rem 1rem}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.88em;overflow-wrap:anywhere}
dt{font-weight:650;margin-top:.9rem}dd{margin:.15rem 0 0}
.high{color:var(--high)}.mid{color:var(--mid)}.low{color:var(--low)}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.5rem .6rem .5rem 0;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:.85rem;color:var(--muted)}
`;

export function usagePage(origin: string): string {
  return `<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nasıl kullanılır? — KKTC Mevzuat</title>
<meta name="description" content="KKTC mevzuatına soru sorma, cevabı okuma ve sistemin sınırları.">
<style>${STYLE}</style>
</head>
<body>
<main>
<p class="muted"><a href="/">KKTC Mevzuat API</a></p>
<h1>Nasıl kullanılır?</h1>
<p>Sorunuzu günlük dille yazın. Sistem KKTC yasa ve tüzüklerinde cevabı içermesi en olası maddeyi bulur ve size o maddenin metnini gösterir. Cevabı kendisi yazmaz, yorum yapmaz; yalnızca alıntılar.</p>
<p class="note"><strong>Bu hukuki tavsiye değildir.</strong> Bir işlem yapmadan, dava açmadan ya da bir hakkınızdan vazgeçmeden önce avukata danışın. Bağlayıcı metin, her cevapta bağlantısı verilen resmî kaynaktır.</p>

<h2>Soru sormak</h2>
<ul>
<li>Olayı tek cümleyle anlatıp ne öğrenmek istediğinizi yazın: <em>“Eski borcum için kâğıt imzalarsam süre yeniden başlar mı?”</em></li>
<li>Yasanın adını biliyorsanız ekleyin: <em>“Ceza Yasası'na göre hırsızlığın cezası nedir?”</em></li>
<li>Her seferinde tek konu sorun.</li>
<li>İsim, kimlik numarası, telefon ya da adres yazmayın. Cevap için gerekmez.</li>
</ul>

<h2>Nereden sorulur?</h2>
<p>En rahatı bir yapay zekâ yardımcısıdır. Özel bağlayıcı (MCP) ekleyebilen bir yardımcının bağlayıcı ayarlarına şu adresi girin, sonra sorunuzu ona sorun:</p>
<p><code>${origin}/mcp</code></p>
<p>Tarayıcıdan denemek için adresin sonundaki soruyu değiştirin:</p>
<p><a href="/v1/answer?format=markdown&amp;q=${encodeURIComponent("İflasımı kendim isteyebilir miyim?")}"><code>${origin}/v1/answer?format=markdown&amp;q=İflasımı kendim isteyebilir miyim?</code></a></p>
<p class="muted">Yeni bir sorunun cevabı 5-10 saniye sürer. Yardımcınız alıntının üstüne kendi yorumunu ekleyebilir; yasada yazan yalnızca alıntıdır.</p>

<h2>Güven düzeyi ne demek?</h2>
<dl>
<dt class="high">Yüksek <span class="muted">(high)</span></dt>
<dd>Bulunan madde büyük olasılıkla sorunuzu cevaplıyor. Yine de maddeyi baştan sona okuyun; istisnalar çoğunlukla sondadır.</dd>
<dt class="mid">Orta <span class="muted">(medium)</span></dt>
<dd>Doğru yere yakın ama kesin değil. Gösterilen diğer alıntılara ve yanında yazan uyarıya da bakın.</dd>
<dt class="low">Düşük <span class="muted">(low)</span></dt>
<dd>Bu alıntıya dayanmayın. Soruyu başka sözcüklerle ya da yasanın adıyla yeniden sorun. Mevzuatta böyle bir kural bulunmuyor da olabilir.</dd>
</dl>

<h2>Ne kadar doğru?</h2>
<p>29 Aralık 2026'da, mahkeme kararlarından hazırlanmış ve sistemin ayarlanmasında kullanılmamış 33 soruyla ölçüldü:</p>
<div class="scroll"><table>
<tr><th>Ölçü</th><th>Sonuç</th></tr>
<tr><td>İlk alıntı doğru madde</td><td>33 sorunun 26'sı</td></tr>
<tr><td>İlk alıntı doğru yasadan</td><td>33 sorunun 30'u</td></tr>
<tr><td>“Yüksek” güvenli cevap doğru</td><td>20 cevabın 19'u</td></tr>
</table></div>
<p class="muted">Soru sayısı az olduğu için bunlar yaklaşık değerlerdir. Kabaca beş sorudan birinde ilk alıntı aradığınız madde olmayabilir.</p>

<h2>Neleri bilmez?</h2>
<ul>
<li><strong>Çok yeni değişiklikler:</strong> Metinler haftada bir resmî sitelerden yenilenir. Resmî Gazete'de dün çıkan bir değişiklik henüz görünmeyebilir. Cevapta varsa “…sayılı yasaya kadar birleştirilmiş” bilgisine bakın.</li>
<li><strong>Uygulama:</strong> Mahkemenin bir maddeyi nasıl yorumladığını tek bir madde anlatmaz. Kararlar ayrıca aranabilir, ama cevabın kendisi mevzuattan gelir.</li>
<li><strong>Başka ülkelerin hukuku:</strong> Türkiye'nin, Güney Kıbrıs'ın ya da AB'nin kuralları burada yoktur.</li>
<li><strong>Tarifeler ve formlar:</strong> Güncel harç, ücret ve başvuru belgeleri için ilgili daireye sorun. Tüzüklerde eski tutarlar kalmış olabilir.</li>
<li><strong>Eksik ya da taranmış metinler:</strong> Bazı eski belgeler taranmış sayfalardan okunmuştur, harf ve rakam hatası içerebilir. Sistem bunu cevapta belirtir.</li>
</ul>

<h2>Sorunuz nereye gider?</h2>
<p>Soru, doğru maddeyi bulmak için Cloudflare ve Google'ın yapay zekâ servislerinde işlenir. Aynı soru yeniden sorulduğunda hızlı cevap verebilmek için soru metni, kim olduğunuza dair bilgi eklenmeden saklanır; 90 günden eski kayıtlar silinir. Siteyi barındıran Cloudflare'in teknik kayıtlarında da istek kısa süre kalır. Bu yüzden sorunuza kişisel bilgi yazmayın. Bir yapay zekâ yardımcısı kullanıyorsanız onun kendi gizlilik kuralları da geçerlidir.</p>

<h2>Yanlış bir cevap mı gördünüz?</h2>
<p>Yardımcınıza “bu cevap yanlış, bildir” deyin. Bildirimde soru metni değil, yalnızca tanınmaz hâle getirilmiş bir özeti ile maddenin adı kaydedilir.</p>
<p class="muted">Metinler <a href="https://mevzuat.gov.ct.tr">mevzuat.gov.ct.tr</a> ve <a href="https://mevzuat.mahkemeler.net">mevzuat.mahkemeler.net</a> adreslerinden otomatik derlenir. Bu site resmî bir kurumun sitesi değildir. <a href="/degisiklikler">Son mevzuat değişiklikleri</a></p>
</main>
</body>
</html>`;
}
