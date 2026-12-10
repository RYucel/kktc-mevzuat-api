/-!
# KKTCLaw.Basic: KKTC mevzuatının yapısal modeli

Hukuk düz Lean değerleri olarak, hatalar veri olarak, kontroller karar
verilebilir fonksiyonlar olarak. Her üretilmiş shard, her belge için bu
fonksiyonların sonucunu açık bir liste olarak yazar ve `by decide` ile
kanıtlar: liste boşsa belge temizdir, değilse her eleman bir bulgudur.

Model github.com/richardsondx/lean-canadian-law (`CaLaw.Basic`, MIT)
örnek alınarak KKTC metinlerine uyarlandı. Yalnızca core Lean; Mathlib yok.

Önemli sınır: Lean, *çıkarılmış veriye göre* bir atfın çözülmediğini
kanıtlar. Atıflar Türkçe metinden düzenli ifadeyle çıkarıldığı için bir
bulgu metinde gerçek bir hata da olabilir, çıkarıcının ya da madde
bölmenin hatası da. Hangisi olduğu `verifications/` altındaki
örneklem kararlarıyla ölçülür (bkz. README).
-/

namespace KKTCLaw

/-- Maddenin yürürlük durumu, madde metnindeki işaretlerden
    ("(Mülga)", "… kaldırılmıştır", "Anayasa Mahkemesi … iptal")
    çıkarılır; `fixes/status.json` ile elle düzeltilebilir. -/
inductive Status where
  | yururlukte
  | mulga
  | iptal
  deriving DecidableEq, Repr

/-- Bir madde. `key` belgedeki kimliğidir (`"body:30A"`); atıflar buna
    bakar. `ord` sıralama değeridir: madde numarası × 100 + ek harfin
    sırası (`30` → 3000, `30A` → 3001). Numaralandırma kontrolü dize
    yerine bu sayıyı karşılaştırır; çekirdekte Nat karşılaştırması
    hızlandırılmıştır, dize karşılaştırması değildir. Mülga maddeler
    silinmez, yer tutucu olarak kalır: aksi halde onlara yapılan
    atıflar yanlışlıkla kırık görünür. -/
structure Section where
  key : String
  ord : Nat
  status : Status
  deriving Repr

/-- Bir yasa, tüzük ya da Anayasa metni.

    Atıflar `(site, hedef, konum)` üçlüleridir. `site` atfın geçtiği
    yer (`"body:12"`, `"baslangic"`, `"ek"`, `"baslik"`). `konum`
    hedefin bakılacak listedeki sırasıdır: iç atıflar için bu belgenin
    madde listesi, dış ve dayanak atıfları için `docIndex`. Generator
    konumu atar; kontrol, o konumda tam olarak hedefin durduğunu tek
    bir liste erişimi ve bir dize karşılaştırmasıyla doğrular. Hedef
    listede yoksa konum listenin uzunluğudur (aralık dışı) ve atıf
    bulgu olur. Kanada projesinde "her atıf için tüm listeyi tara"
    biçimi büyük yasalarda belleği tüketmişti; bu biçim onun yerine. -/
structure Instr where
  id : String
  sections : List Section
  internalRefs : List (String × String × Nat)
  externalRefs : List (String × String × Nat)
  parentRefs : List (String × String × Nat)
  deriving Repr

/-- Listenin `n`'inci elemanı (0'dan). Kendi tanımımız: çekirdekte
    `decide` ile sade biçimde indirgenir, sürümden bağımsızdır. -/
def nth? {α : Type} : List α → Nat → Option α
  | [], _ => none
  | a :: _, 0 => some a
  | _ :: as, n + 1 => nth? as n

/-- Belgenin madde kimlikleri, sırasıyla. -/
def keys (i : Instr) : List String :=
  i.sections.map (·.key)

/-- Konumu verilen listede tam olarak hedefi göstermeyen atıflar. -/
def unresolved (xs : List String) (refs : List (String × String × Nat)) : List (String × String) :=
  refs.filterMap fun r =>
    if nth? xs r.2.2 == some r.2.1 then none else some (r.1, r.2.1)

/-- Belgenin kendi olmayan maddesine yaptığı atıflar. -/
def internalFaults (i : Instr) : List (String × String) :=
  unresolved (keys i) i.internalRefs

/-- Külliyatta bulunmayan yasaya yapılan atıflar ("N/YYYY sayılı …
    Yasası" çözülemedi). `index` tüm belge kimliklerinin listesidir. -/
def externalFaults (index : List String) (i : Instr) : List (String × String) :=
  unresolved index i.externalRefs

/-- Tüzüğün dayandığı yasa bulunamadı (hedef `""`) ya da indekste yok. -/
def parentFaults (index : List String) (i : Instr) : List (String × String) :=
  unresolved index i.parentRefs

/-- Numaralandırma tutarlılığı: sıralama değeri kendinden önceki en
    büyük değerden büyük olmayan maddeler (aynı numara ikinci kez ya da
    geriye giden numara). Liste boşsa maddeler kesin artan sıradadır,
    dolayısıyla her madde numarası tektir. Doğrusal: her madde bir kez
    karşılaştırılır. -/
def orderFaults (i : Instr) : List String :=
  go i.sections none
where
  go : List Section → Option Nat → List String
    | [], _ => []
    | s :: ss, none => go ss (some s.ord)
    | s :: ss, some prev =>
      if Nat.blt prev s.ord then go ss (some s.ord) else s.key :: go ss (some prev)

/-- Çözülen ama yürürlükte olmayan (mülga ya da iptal) maddeye iç atıf. -/
def repealedRefs (i : Instr) : List (String × String) :=
  i.internalRefs.filterMap fun r =>
    match nth? i.sections r.2.2 with
    | some s => if s.key == r.2.1 && s.status != Status.yururlukte then some (r.1, r.2.1) else none
    | none => none

end KKTCLaw
