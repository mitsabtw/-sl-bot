# shufflebot

Shuffle Lab'in Instagram hesabını kendi kendine yürüten küçük bir bot. GitHub Actions üzerinde,
Instagram'ın resmi API'siyle çalışır; şifre kullanmaz.

## Ne yapar

- Her akşam **20:00**'de (İstanbul) kuyruktaki sıradaki videoyu kapağı ve açıklamasıyla paylaşır.
- Paylaşımın ardından klasik "numaranı yaz" yorumunu atar. YouTube ve Roblox davetleri de hazır; `config.json` → `own_comments` listesine
  `ytinv` ve `roblox` eklenirse onları da yazar.
- **48 saat sonra** cevap yorumunu atar.
- Yarım saatte bir yeni yorumlara bakar ve her seferinde farklı bir cümleyle yanıt verir.
  Cevap açıklanmadan önce doğru ve yanlış tahminlere aynı türden yanıt verir, yani cevabı sızdırmaz.
  Spam, hakaret ve anlamadığı yorumları geçer.
- O gün hesapta elle bir paylaşım yapıldıysa o gün paylaşmaz. Kuyruktaki bir videoyu elle paylaşırsan
  bunu fark eder, tekrar paylaşmaz ve sıradakine geçer.
- Bir sorun olursa (video kabul edilmedi, anahtar geçersiz, kuyrukta 3 video kaldı) bu depoda bir
  **issue** açar; GitHub bunu e-postayla bildirir. Sorun düzelince issue'yu kendisi kapatır.

## Yapamadıkları

- **Yorum sabitleyemez.** Instagram'ın API'sinde sabitleme yok. Yorumu yazar; sabitlemek uygulamadan tek dokunuş.
- **Profil biyografisini değiştiremez.**
- **Her yoruma yanıt veremez.** Güvenli kalmak için çalışma başına 4, günde en fazla 180 yanıt yazar
  (`config.json` → `replies`).

## Dosyalar

| Dosya | Ne |
|---|---|
| `queue.json` | Paylaşım sırası. `{"id": "p40", "date": "2026-12-24"}` yazılırsa o gün paylaşılır. |
| `posts.json` | Her videonun açıklaması ve yorum metinleri (cevaplar burada değil). |
| `secrets.enc` | Cevaplar, `BOT_KEY` ile şifreli. |
| `docs/media/` | Videolar ve kapaklar. Instagram dosyaları buradan indirir. |
| `config.json` | Saat, limitler, hangi yorumların atılacağı. |
| `bot/` | Botun kodu (yalnızca Python standart kütüphanesi). |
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
- `tick`: normal çalışma (zamanlayıcı bunu yarım saatte bir kendisi yapar).
- `status`: kuyruğu gösterir.

## Durdurma

`config.json` içinde `"paused": true` yap ya da depo köküne `PAUSE` adında boş bir dosya ekle. Geri alınca devam eder.
