# shufflebot

Shuffle Lab'in Instagram hesabını kendi kendine yürüten küçük bir bot. GitHub Actions üzerinde,
Instagram'ın resmi API'siyle çalışır; şifre kullanmaz.

## Ne yapar

- Her akşam **20:00**'de (İstanbul) kuyruktaki sıradaki videoyu kapağı ve açıklamasıyla paylaşır.
- Paylaşımın ardından klasik "numaranı yaz" yorumunu atar. YouTube ve Roblox davetleri de hazır; `config.json` → `own_comments` listesine
  `ytinv` ve `roblox` eklenirse onları da yazar.
- **48 saat sonra** cevap yorumunu atar.
- Yeni yorumlara her seferinde farklı bir cümleyle yanıt verir.
  Cevap açıklanmadan önce doğru ve yanlış tahminlere aynı türden yanıt verir, yani cevabı sızdırmaz.
  Spam, hakaret ve anlamadığı yorumları geçer.
- **Tek uyanışta işi bitirir.** Bot her uyandığında tur tur çalışır: yanıt bekleyen yorum kaldıkça,
  yeni video paylaşıldıktan sonraki ilk 90 dakika boyunca ve paylaşım saatine 20 dakikadan az kaldıysa
  aynı çalışmanın içinde devam eder (bir çalışma en çok yaklaşık 3 saat sürer). Her turdan sonra kayıtlarını saklar.
- O gün hesapta elle bir paylaşım yapıldıysa o gün paylaşmaz. Kuyruktaki bir videoyu elle paylaşırsan
  bunu fark eder, tekrar paylaşmaz ve sıradakine geçer.
- Bir sorun olursa (video kabul edilmedi, anahtar geçersiz, kuyrukta 3 video kaldı) bu depoda bir
  **issue** açar; GitHub bunu e-postayla bildirir. Sorun düzelince issue'yu kendisi kapatır.

## Yapamadıkları

- **Yorum sabitleyemez.** Instagram'ın API'sinde sabitleme yok. Yorumu yazar; sabitlemek uygulamadan tek dokunuş.
- **Profil biyografisini değiştiremez.**
- **Sınırsız hızda yanıt yazmaz.** Instagram'ı kızdırmamak için turda 10, saatte yaklaşık 75, günde en fazla 500 yanıt yazar
  (`config.json` → `replies` ve `rounds`). Günlük 500'ün 150'si yeni videonun ilk 3 saatine ayrılıdır; eski videolar kalan 350'yi kullanır.
  Instagram bir yanıtı "çok fazla" diye reddederse 12 saat yanıt yazmaz ve issue açar.
- **Kendi kendine uyanamaz.** Onu bir zamanlayıcı uyandırır: GitHub'ın kendi zamanlayıcısı (güvenilir değil, bazen saatlerce
  hiç çalışmıyor) ya da dışarıdan `workflow_dispatch` çağrısı yapan bir servis (cron-job.org gibi).

## Dosyalar

| Dosya | Ne |
|---|---|
| `queue.json` | Paylaşım sırası. `{"id": "p40", "date": "2026-12-24"}` yazılırsa o gün paylaşılır. |
| `posts.json` | Her videonun açıklaması ve yorum metinleri (cevaplar burada değil). |
| `secrets.enc` | Cevaplar, `BOT_KEY` ile şifreli. |
| `docs/media/` | Videolar ve kapaklar. Instagram dosyaları buradan indirir. |
| `config.json` | Saat, limitler, hangi yorumların atılacağı. |
| `bot/` | Botun kodu (yalnızca Python standart kütüphanesi). |
| `tools/run.sh` | GitHub Actions'ın çağırdığı betik: turu çalıştırır, kayıtları saklar, bot isterse bir tur daha başlatır. |
| `tests/` | Sahte bir Instagram sunucusuyla uçtan uca testler: `python3 tests/run_tests.py` |
| `state` dalı | Botun kendi kayıtları (ne paylaşıldı, hangi yoruma yanıt verildi). Elle dokunma. |

## Gizli değişkenler

Settings → Secrets and variables → Actions:

- `IG_TOKEN`: Meta panelinden alınan Instagram erişim anahtarı. Başka hiçbir yere yazılmaz.
- `BOT_KEY`: cevap dosyasının şifresi.

Anahtarın süresi dolmaya yaklaşırsa bot issue açarak haber verir.

## Elle çalıştırma

Actions → **bot** → *Run workflow*:

- `dry`: hiçbir şey değiştirmeden ne yapacağını ve bir sorun olup olmadığını gösterir.
- `tick`: normal çalışma (zamanlayıcının yaptığı şey). Yapılacak iş varsa uzun sürebilir, bu normal.
- `status`: kuyruğu gösterir.

## Durdurma

`config.json` içinde `"paused": true` yap ya da depo köküne `PAUSE` adında boş bir dosya ekle. Geri alınca devam eder.
