<p align="center">
  <img src="assets/brand/logo.png" alt="vlogkit" width="320">
</p>

<p align="center">
  <b>Ne istediğini yaz, kurguyu yapay zekâ yapsın.</b><br>
  Claude Code ya da Codex ile kendi Mac'inde video kurgusu: ham çekimden Short'a, Reels'e, uzun videoya.
</p>

<p align="center">
  <img src="assets/brand/studio.jpg" alt="vlogkit Stüdyo: sohbet, kurgulanmış video, plan şeridi ve lisans kartı" width="860">
</p>

## Kurulum

Terminal'i aç (⌘ + boşluk, "Terminal" yaz), bu satırı yapıştır ve Enter'a bas:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/abdulkadirerdem/vlogkit-studio/main/install.sh)"
```

Bu satır yalnız Stüdyo'yu kurar (~150 MB, bir iki dakika, şifre sormaz) ve tarayıcıda açar. **vlogkit Stüdyo** masaüstüne ve Uygulamalar klasörüne eklenir: sonraki seferlerde ⌘ + boşluk ile "vlogkit" yazman yeter. Video araçları, konuşma modeli, müzik kütüphanesi ve yapay zekâ ajanı Stüdyo'nun kurulum ekranından, boyutları görünerek tek tıkla kurulur. Adım adım anlatım: **[KURULUM.md](KURULUM.md)**.

**Windows 10 / 11:** PowerShell'i aç (Başlat > "PowerShell"), bu satırı yapıştır ve Enter'a bas:

```powershell
irm https://raw.githubusercontent.com/abdulkadirerdem/vlogkit-studio/main/install.ps1 | iex
```

Windows'ta bugün Stüdyo ve **3B animasyon** işleri çalışır; ham çekim analizi araçlarının bir kısmı (yüz gizleme, arka plan değiştirme, yerel video modeli) Apple'ın çerçevelerini kullandığı için yalnız Mac'te.

Gerekenler:
- Apple Silicon bir Mac (M1 ve sonrası), macOS 14 ya da sonrası; ya da Windows 10 / 11 (64 bit)
- Claude Pro / Max ya da ChatGPT Plus / Pro aboneliği (kurgu bu abonelikle yapılır, ayrıca ücret yok)

## Neler yapar

- Ham klasörünü izler, iyi anları bulur; Short, Reels ya da uzun video kurgular.
- Altyazı, kanca başlığı, renk, ses seviyesi, müzik ve efekt ekler, teslimden önce kendi kurgusunu denetler.
- Telifsiz müzik adaylarını sahnenin altında dinletir; seçimi sen yaparsın.
- **Kendi şarkın ya da sesin:** bitmiş videonun altındaki **Ses ekle** ile mp3'ünü seçersin. Şarkı videoya göre kesilir ya da döngüye girer, konuşmanın altında kısılır, sessiz videoda teslim seviyesine çıkar. Konuşma kaydı (seslendirme) videonun ana sesi olur; kurgu sonra bu sese göre düzenlenir: altyazı, kelime kesimi, cümlelere göre planlar (`vlogkit ses-ekle`).
- **Yazı stili:** videodaki bütün yazıların fontunu ve görünümünü (kontur, gölge, kutu, neon, manşet…) tek ayarla değiştirirsin; Türkçe harfleri çizen 10 font ailesi ve 9 hazır stil gelir, kendi fontunu da ekleyebilirsin.
- Videonun altındaki plan şeridinden bir anı seçip yorum yazarsın, düzeltmeyi ajan yapar.
- **Sürümler ve denemeler (isteğe bağlı):** her sohbet kartı kendi sürümünü oynatır; bir sürümden farklı senaryoları sırayla deneyip karşılaştırırsın, ana kurgu bozulmaz.
- Her videonun yanına kullandığı müziklerin lisansını ve telif itiraz metnini koyar.
- **3B animasyon ("Peki ya...?" videoları):** konuyu yazarsın; ajan hesabı yapar, senaryoyu yazar, Blender'da gerçekçi iskeletli karakterlerle sahneleri kurar, kanalın tek Türkçe sesiyle (yerel, ücretsiz) seslendirir, sayaç ve altyazıyla dikey video çıkarır. Çekim gerekmez.
- **Senaryolar:** Claude viral olabilecek "Peki ya?" fikirlerini araştırır, beş ölçütle puanlar ve sahne sahne yazar; Stüdyo'daki Senaryolar sayfasından birini seçersin, video o senaryodan üretilir.
- **Paylaşım paketi:** bitmiş videonun altındaki YouTube, Instagram ve TikTok düğmeleri; Claude her platform için başlık, açıklama, etiketler ve kapak hazırlar, sen kopyalayıp yükleme sayfasında paylaşırsın (hesap bağlama ya da uygulama onayı gerekmez).

Videoların bilgisayarından çıkmaz: aboneliğindeki yapay zekâya yalnız yazdıkların, ajanın baktığı kareler ve konuşma dökümleri gider.

## Bilgisayarına neler kurulur

| Parça | Ne işe yarar | Disk | Nereden |
|---|---|---|---|
| vlogkit, Python ortamı, uv | Stüdyo'nun kendisi | ~0,15 GB | Terminal'deki satır |
| Apple geliştirici araçları ve Homebrew | git, derleyici, paket yöneticisi (birçok Mac'te zaten var) | ~2 GB | Kurulum ekranı |
| ffmpeg, whisper, aubio | video, konuşma ve müzik araçları (bağımlılıklarıyla ~115 paket) | ~1,5 GB | Kurulum ekranı |
| Konuşma modeli (whisper large-v3-turbo) | konuşmayı internetsiz yazıya döker | 1,5 GB | Kurulum ekranı |
| Müzik ve ses kütüphanesi | lisanslı müzik ve efektler | ~0,1 GB | Kurulum ekranı |
| Claude Code ya da Codex | kurguyu yapan ajan | ~0,2 GB | Kurulum ekranı |
| **Toplam** | | **~5,5 GB** | (geliştirici araçları varsa ~3,5 GB) |

Mac'inde zaten olan parçalar (Homebrew, ffmpeg-full, whisper, aubio, Hugging Face'ten indirilmiş konuşma modeli) kurulum ekranında "Kurulu" görünür ve yeniden indirilmez.

İsteğe bağlı **3B animasyon** parçaları (Ayarlar > Kurulum): Blender ~1 GB, 3B karakter ve mekân kütüphanesi ~0,61 GB (CC0: MakeHuman, Quaternius, Mesh2Motion, Poly Haven, NASA), Türkçe ses modeli ~5 GB (VoxCPM2, Apache-2.0; yerel ve ücretsiz).

İsteğe bağlı **yerel video modeli** (ham çekimi parça parça izler; Ayarlar > Yerel model): Qwen3.5 2B ~2,4 GB, 4B ~3,7 GB, 9B ~6,6 GB. Mac'inin belleğine uymayan kurulamaz; uygun olanın yanında "önerilen" yazar.

**Çalışırken:** Yapay zekâ bulutta, aboneliğinle çalışır; bilgisayarını yoran kısım video derlemesidir. Derleme sırasında işlemci ve ekran kartı tam yükte çalışır ve büyük ara dosyalar yazılır (4K'da 4 dakikalık bir video için ~30 GB). Ayarlar > **Depolama** eskilerini siler. Bellek: Stüdyo ~0,2 GB, konuşma tanıma ~2 GB, yerel model 3-10 GB (boyutuna göre).

## Güncelleme

Stüdyo açıkken saatte bir yeni sürüme bakar; çıkınca sol altta **Güncelleme var** yazar, tek tıkla güncellenir. Projelerin, videoların ve ayarların değişmez. Sürüm numarası sol altta yazar; kaldırmak da **Ayarlar** > **Sürüm ve kaldırma**'dan.

## Lisans

© Abdulkadir Erdem. [PolyForm Noncommercial 1.0.0](LICENSE) ve ek izin: kendi videolarını yapıp yayınlamak serbest, para kazanan kanallar dahil. Yazılımı satmak, ücretli hizmet olarak sunmak ya da ticari bir ürüne katmak yazılı izin ister.
