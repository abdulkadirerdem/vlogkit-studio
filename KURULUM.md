<p align="center"><img src="assets/brand/icon.png" alt="" width="72"></p>

# vlogkit kurulumu

İki adım: Terminal'de bir satır Stüdyo'yu kurar, kalanını Stüdyo'nun kurulum ekranından tıklayarak kurarsın.

**Gerekenler:** Apple Silicon bir Mac (M1 ve sonrası), macOS 14 ya da sonrası, yönetici hesabı ve Claude Pro / Max ya da ChatGPT Plus / Pro aboneliği.

## 1. Stüdyo'yu kur (1-2 dakika, ~150 MB)

1. **Terminal**'i aç: ⌘ + boşluk, "Terminal" yaz, Enter.
2. Bu satırı yapıştır ve Enter'a bas:

   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/abdulkadirerdem/vlogkit-studio/main/install.sh)"
   ```

Bu adım yalnız Stüdyo'yu kurar (vlogkit, Python ortamı ve uv), **vlogkit Stüdyo** uygulamasını masaüstüne ve Uygulamalar klasörüne (`~/Applications`) koyar ve Stüdyo'yu tarayıcıda açar. Şifre sormaz.

## 2. Kurulum ekranından kalanları kur

Stüdyo ilk açıldığında kurulum ekranı çıkar. Her satırda ne olduğu ve boyutu yazar:

| Adım | Boyut | Nasıl |
|---|---|---|
| Apple geliştirici araçları ve Homebrew | ~2 GB | **Terminal'de kur**: Mac şifren sorulur (yazarken görünmez). "Command Line Tools" penceresi açılırsa **Yükle**. |
| Video ve ses araçları (ffmpeg, whisper, aubio) | ~1,5 GB | **Kur**: arka planda, ilerlemesiyle |
| Konuşma modeli | 1,5 GB | **İndir** |
| Müzik ve ses kütüphanesi | ~90 MB | **İndir** |
| Yapay zekâ ajanı: Claude Code ya da Codex | ~0,2 GB | **Kur**, sonra **Giriş yap**: Terminal ve tarayıcı açılır, hesabınla onayla |
| İsteğe bağlı, 3B animasyon için: Blender, 3B kütüphane, Türkçe ses modeli | ~1 GB + 0,61 GB + 5 GB | **Kur** / **İndir** (Homebrew ile Blender) |

İlk satırdan sonra **Hepsini kur** kalanları sırayla kurar. Mac'te zaten olan araçlar (ör. ffmpeg-full, whisper) ve Hugging Face'ten indirilmiş konuşma modeli "Kurulu" görünür, yeniden kurulmaz; yalnız eksikler kurulur. Hepsi bitince ekran "Hazır" der. Sonraki seferlerde ⌘ + boşluk ile "vlogkit" yazıp Enter'a basman ya da masaüstündeki **vlogkit Stüdyo**'ya çift tıklaman yeter. Uygulama Launchpad'de ve Finder'ın Uygulamalar listesinde de görünür; Dock'a sürükleyip sabitleyebilirsin.

## Windows

Windows 10 / 11 (64 bit). PowerShell'i aç (Başlat > "PowerShell"), yapıştır, Enter:

```powershell
irm https://raw.githubusercontent.com/abdulkadirerdem/vlogkit-studio/main/install.ps1 | iex
```

Stüdyo tarayıcıda açılır, masaüstüne ve Başlat menüsüne **vlogkit Stüdyo** eklenir. Kurulum ekranında: Video araçları (FFmpeg, winget ile), Git for Windows (Claude Code'un komut kabuğu), müzik kütüphanesi, Blender, 3B kütüphane, Türkçe ses modeli ve Claude Code (**Kur**, sonra **Giriş yap**: PowerShell penceresi açılır, tarayıcıda onayla). winget yoksa Microsoft Store'dan "App Installer"ı kur.

Windows'ta bugün Stüdyo ve 3B animasyon işleri çalışır. Ham çekim analizindeki Apple'a özel araçlar (yüz/plaka gizleme, arka plan değiştirme, Apple ile büyütme ve yavaş çekim, yerel video modeli) yalnız Mac'te. Güncellemek için kurulum satırını tekrar çalıştır.

## Kullanım

- Videolarını `~/yt-vlogs` içine koy (ör. `~/yt-vlogs/tatil/ham/`). Stüdyo'da **Video** ile seç ya da pencereye sürükle.
- Ne istediğini yaz: "Bu klasördeki ham çekimlerden 40 saniyelik bir Short yap". **Görev** menüsünde hazır istekler var.
- Kurgu bitince video Stüdyo'da oynar. Altındaki plan şeridinden bir anı seçip yorum yaz; düzeltmeyi ajan yapar.
- Kendi şarkını ya da konuşma kaydını eklemek için bitmiş videonun altındaki **Ses ekle**'ye bas, **Müzik** ya da **Konuşma kaydı**'nı seç ve dosyanı seç (ya da dosyayı yazma kutusuna sürükle). Sesli kopya videonun yanına `_muzikli` ya da `_sesli` ekiyle yazılır, orijinal değişmez. Konuşma kaydından sonra "sese göre altyazı ekle" gibi düzenlemeler istenebilir.
- Kullanılan müziklerin lisansı videonun yanındaki `.lisans.md` dosyasında ve sağ üstteki **Lisanslar** kartında. Platform telif talebi gönderirse oradaki itiraz metnini kullan.

## Yazı fontu ve stili

Bitmiş videonun altındaki **Yazı stili** düğmesi, videonun kendi karesi üstünde hazır stilleri (Klasik, Kalın kontur, Kutulu, TikTok, Gölgeli, Neon, Minimal, Sarı, Manşet) ve fontları gösterir. Birini seçip **Uygula ve yeniden derlet**'e basınca bütün yazılar (altyazı, kanca başlığı, bölüm kartı) yeni stille derlenir. **Yalnız bu varyant** işaretliyse projenin diğer varyantları değişmez. Hiç seçmezsen videolar eskisi gibi görünür.

- **Kendi fontun:** seçicideki **+ Kendi fontunu ekle (.ttf / .otf)** ya da dosyayı `~/yt-vlogs/vlogkit/assets/fonts/user/` klasörüne kopyala. Türkçe harflerden (ğ, İ, ş…) biri eksikse font kesik çizgiyle işaretlenir; o fontta bu harfler kutu çıkar.
- **Terminalden:** `uv run vlogkit yazi` fontları ve stilleri listeler, örnek sayfasını `build/yazi/` altına yazar. `uv run vlogkit yazi PROJE --stil neon --font anton` projeye kaydeder.
- Gelen fontların hepsi SIL Open Font License ile dağıtılır; lisansları `assets/fonts/` içinde fontun yanında.

## İsteğe bağlı: sürümler ve denemeler

Varsayılan kapalı. İki yoldan açılır: bir videonun altındaki **Dene: Farklı senaryolar** düğmesi (kapalıyken de görünür, tıklayınca uyarıyla açtırır ve o videodan hemen deneme başlatır) ya da sol alttaki **Ayarlar** > **Depolama** > **Sürümler ve denemeler**. Açıkken:

- Her sohbet kartı kendi videosunu oynatır. Video sonradan yeniden derlenirse eski kartlar değişmez, "Sürüm N · eski" yazar.
- Bir videonun altındaki **Dene: Farklı senaryolar** ile aynı sürümden farklı senaryolar yazarsın (her satır bir deneme, en fazla 5). Her biri ana işin altında ayrı bir sohbet olur, projenin kopyasında çalışır ve ana videoya dokunmaz.
- Denemeler **sırayla** çalışır: her biri tam bir derleme yapar, Mac'i yormamak için önceki işler ve 3B render'lar bitmeden sıradaki başlamaz. Bekleyen bir denemeyi **Sıradan çıkar** ile iptal edebilirsin.
- Disk: kısa bir video için sürüm başına ~30 MB, uzun 4K videoda birkaç GB. Sohbeti silince sürümleri de silinir.

## İsteğe bağlı: yerel video modeli

Sol alttaki **Ayarlar** > **Yerel model**. Ham çekimi parça parça izleyip ajanın doğru anı bulmasına yardım eder; kurulu olmasa da her şey çalışır. Mac'inin belleğine uymayan model kurulamaz; uygun olanın yanında **önerilen** yazar:

| Model | Disk | En az bellek |
|---|---|---|
| Qwen3.5 2B | ~2,4 GB | 8 GB |
| Qwen3.5 4B | ~3,7 GB | 16 GB |
| Qwen3.5 9B | ~6,6 GB | 16 GB (24 GB'tan önerilen) |

## Güncellemeler

Stüdyo açıkken saatte bir yeni sürüme bakar; çıkınca sol altta **Güncelleme var** yazar. Tıkla, yeniliklere bak, **Güncelle**. Stüdyo kendini yeniden açar; projelerin, videoların ve ayarların değişmez. Bir iş çalışırken güncelleme yapılmaz.

## Sorun çıkarsa

- **Stüdyo açılmıyor:** Terminal'de `cd ~/yt-vlogs/vlogkit && uv run vlogkit open`. Günlük: `~/yt-vlogs/vlogkit/build/ui/server.log`.
- **Neyin eksik olduğunu gör:** `cd ~/yt-vlogs/vlogkit && uv run vlogkit doctor`.
- **Uygulama eski ikonla duruyor ya da yenilenemedi:** macOS onu korur; masaüstündekini ve `~/Applications`'takini çöpe at, kurulum satırını tekrar çalıştır.
- **Spotlight'ta çıkmıyor (eski kurulum):** `cd ~/yt-vlogs/vlogkit && uv run vlogkit shortcut` uygulamayı Uygulamalar klasörüne de ekler.
- **Bir adım yarıda kaldı:** Kurulum ekranında aynı düğmeye tekrar bas; ilk satır için kurulum komutunu tekrar çalıştırmak da güvenli.
- **Disk doluyor:** **Ayarlar** > **Depolama** > Ara dosyalar eski derlemelerin büyük ara dosyalarını siler; teslim videoların kalır.

## Kaldırma

**Ayarlar** > **Sürüm ve kaldırma**:

- **Uygulamayı kaldır:** vlogkit'i, masaüstündeki ve Uygulamalar'daki uygulamayı siler.
- **Uygulamayı ve kurulan paketleri kaldır:** ayrıca vlogkit'in kurduğu video araçlarını, konuşma modelini ve yerel video modellerini siler. vlogkit'ten önce Mac'te olanlar kalır.

Önce silinecekler boyutlarıyla listelenir. Videoların ve teslim dosyaların kalır; projelerin ve iş geçmişin `~/yt-vlogs/vlogkit-yedek-<tarih>` klasörüne yedeklenir. Homebrew, Apple geliştirici araçları ve Claude Code / Codex başka uygulamalar da kullanabileceği için kalır.

## Lisans

Haklar geliştiricisine aittir ([LICENSE](LICENSE)). Kendi videolarını yapıp yayınlamak için, para kazanan kanallarda da serbestçe kullanabilirsin. Yazılımı satmak, ücretli hizmet olarak sunmak ya da ticari bir ürüne katmak için yazılı izin gerekir.
