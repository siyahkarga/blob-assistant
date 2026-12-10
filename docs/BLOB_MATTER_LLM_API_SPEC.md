# Blob Matter — LLM & MCP Agent API Tasarım Şartnamesi

> **Hedef:** Blob Matter eklentisini, herhangi bir LLM / MCP ajanının (My_Assistant, Claude, Gemini, Codex vb.) Blender'ın UI/context tuzaklarına takılmadan tek çağrıda, deterministik ve doğrulanabilir şekilde kontrol edebilmesi için üst-seviye bir **`llm_api`** katmanı eklemek.

---

## 1. Neden Gerekli? (Canlı Ajan Loglarında Görülen Gerçek Sorunlar)

`blob_matter` şu an insan kullanıcı için UI odaklı çok güçlü bir paket (331+ operatör), ancak bir LLM/MCP ajanı `bpy` üzerinden kontrol etmeye çalıştığında 6 yapısal sorunla karşılaşıyor:

1. **Operatör keşif karmaşası (331 operatör, dağınık önekler):**
   - Ana kırma butonu `bpy.ops.object.set_fractured_object` altında, yeniden kırma `bpy.ops.object.scatter_points` altında, grup kırma `bpy.ops.blob_fracture.fracture_all`, node akışı `bpy.ops.blobfx.new_setup`, bake `bpy.ops.blob_matter.bake_simulations`, zemin `bpy.ops.blob_matter.add_ground` altında.
   - LLM `fracture_all` veya `blobfx.new_setup` gibi yanlış operatörlere sapıyor.
2. **UI `context` / `poll()` kırılganlığı:**
   - MCP socket timer'ı içinde `bpy.context.area` varsayılan olarak `None` gelir; `VIEW_3D` veya `active_object` seçimi bekleyen operatörler `poll() failed, context is incorrect` ya da sessiz `{'CANCELLED'}` döndürür.
3. **İç `core/api.py` ile Panel/UI dünyasının ayrılığı:**
   - Mevcut `core/api.py` (v0.35) node/script iç hesaplaması için ayrı gizli owner nesneleri kullanıyor; panel listesine, otomatik `Ground` oluşturmaya ve `bake_simulations` akışına doğrudan bağlı değil.
4. **Yapısal geri bildirim eksikliği:**
   - `bpy.ops.*` sadece `{'FINISHED'}` veya `{'CANCELLED'}` döndürür; kaç parça üretildi, `Ground` oluştu mu, kaç frame bake edildi, hata nedeni neydi bilgisi makine-okunur (JSON) olarak dönmüyor.
5. **İdempotent olmama / önceden kırılmış obje tuzağı:**
   - Sahnede daha önce kırılıp gizlenmiş (`is_fractured=True`) bir obje varsa `set_fractured_object()` `Warning: Select a mesh object to fracture` ile iptal oluyor ve `Ground` oluşmuyor.
6. **Çok adımlı kırılganlık:**
   - "Küpü 3m yukarı al, 1000 parçaya kır, zemin ekle, 100 frame bake et" gibi tek bir kullanıcı isteği şu an 5 ayrı operatör + gizli property yolunu (`obj.blob_fracture.scatter_props.uniform_settings.point_count`) doğru sırayla bilmeyi gerektiriyor.

---

## 2. Nasıl Olmalı? (Mimari Tasarım)

Mevcut UI panellerini ve `core/api.py` kontratını **hiç bozmadan**, ince bir cephe (facade) modülü eklenmeli:

- **Modül yolu:** `core/llm_api.py`
- **Tek satır erişim noktası:**
  - Python içinden: `import bpy; bm = bpy.app.driver_namespace["blob_matter_llm"]` (veya `from bl_ext.user_default.blob_matter import llm_api`)
  - İsteğe bağlı tek Blender operatörü: `bpy.ops.blob_matter.llm_exec(action=..., params_json=...)` (MCP üzerinden tek JSON çağrısı için)

### Temel Tasarım İlkeleri
1. **Sıfır UI-Context Bağımlılığı:** Hiçbir fonksiyon aktif seçime (`context.active_object`) veya `VIEW_3D` `poll()` kontrolüne bağımlı olmamalı; hedef objeyi her zaman açık isimle (`object_name="Cube"`) almalı ve gerekiyorsa kendi içinde güvenli `temp_override` kurmalı.
2. **Standart JSON Dönüş Sözleşmesi (Her Fonksiyon İçin Aynı Şema):**
   ```python
   {
       "ok": True,                 # False ise işlem gerçekten başarısızdır (asla sessiz CANCELLED yok!)
       "action": "fracture",
       "error": "",                # ok=False ise net, aksiyon alınabilir hata mesajı
       "warnings": [],             # ör. ["5 pieces skipped collision"]
       "object": "Cube",
       "pieces_count": 1000,
       "ground": {"exists": True, "name": "Ground", "z": 0.0},
       "simulation": {"baked": True, "frame_start": 1, "frame_end": 100, "elapsed_sec": 1.4},
       "scene_objects": 5,
   }
   ```
3. **Panel ile %100 Tutarlı (UI Eşdeğeri):**
   - `llm_api.fracture(...)` çağrıldığında kullanıcı Blender arayüzünde **"Fracture It" → parça sayısı → Ground → Bake** yapmış gibi **aynı panel listesinde görünmeli**, kullanıcı sonradan Blender UI'ından ayarları düzenleyip oynatabilmeli.
4. **İdempotent (Tekrar Çalıştırılabilir) Davranış:**
   - Hedef obje zaten `is_fractured=True` ise `CANCELLED` verip başarısız olmak yerine `refracture=True` (varsayılan) ile doğrudan `point_count` güncelleyip temiz yeniden kırmalı (veya `replace=True` ile temiz yeniden kurmalı).
5. **Kendi Kendini Tanıtan Şema (`describe()`):**
   - `bm.describe()` çağrıldığında desteklenen tüm aksiyonları, parametre tiplerini, varsayılanlarını ve 1'er satırlık kullanım örneklerini JSON olarak döndürmeli (MCP / LLM ajanları bu şemayı 1 çağrıda okuyup 331 operatör aramak zorunda kalmaz!).

---

## 3. Önerilen Çekirdek Fonksiyon Seti (`core/llm_api.py`)

| Fonksiyon | Amaç | Ana Parametreler |
|---|---|---|
| `describe()` | Tüm LLM API şemasını ve sürümünü JSON döndürür | — |
| `scene_summary()` | Sahnede kırık objeler, parça sayıları, Ground, Blast, Debris/Smoke ve Bake durumunu döndürür | — |
| `fracture(...)` | **Tek çağrıda uçtan uca kır + Ground + isteğe bağlı Bake** | `object_name`, `pieces=100`, `pattern="UNIFORM"`, `location=None`, `auto_ground=True`, `ground_z=0.0`, `bake=False`, `frame_start=1`, `frame_end=100`, `refracture_if_exists=True` |
| `ensure_ground(...)` | Sahne zeminini (Ground) oluşturur / yüksekliğini ve sürtünmesini ayarlar | `z=0.0`, `friction=0.5`, `restitution=0.0`, `enabled=True` |
| `bake(...)` | Sahnedeki tüm Blob Matter simülasyonlarını (RBD + FX) bake eder ve gerçek süreyi/kareyi döner | `frame_start=None`, `frame_end=None`, `play=False`, `set_frame=None` |
| `free_cache(...)` | Simülasyon önbelleğini temizler | `object_name=None` |
| `add_blast(...)` | Belirli konum ve karede patlama (Blast) ekler | `location=(0,0,1)`, `frame=10`, `strength=50.0`, `radius=3.0` |
| `add_fx(...)` | Kırık objeye Debris veya Smoke katmanı ekler | `object_name`, `kind="debris"\|"smoke"`, `preset=None` |
| `reset_scene(...)` | Temiz çalışma sahnesi (isteğe bağlı yeni küp/küre + ışık + kamera) hazırlar | `primitive="cube"\|"sphere"\|None`, `location=(0,0,0)`, `size=2.0` |

### Örnek Tek-Satır LLM Kullanımı (Hedeflenen Deneyim)
```python
import bpy
bm = bpy.app.driver_namespace["blob_matter_llm"]
result = bm.fracture(
    object_name="Cube",
    location=(0, 0, 3.0),
    pieces=1000,
    auto_ground=True,
    bake=True,
    frame_start=1,
    frame_end=100,
)
```

---

## 4. Kabul / Doğrulama Testleri (O Projede Çalıştırılacak)

Yeni `core/llm_api.py` eklendikten sonra şu 5 senaryo hem GUI hem MCP timer (`context.area == None`) üzerinden geçmelidir:

1. **Sıfırdan Kırma + Otomatik Ground + 1000 Parça + Bake:** `bm.fracture("Cube", location=(0,0,3), pieces=1000, auto_ground=True, bake=True, frame_end=100)` → `ok=True`, `pieces_count==1000`, `ground.exists==True`, `simulation.baked==True`, `frame_end==100`.
2. **İdempotent Tekrar Kırma:** Aynı `Cube` üzerinde `pieces=250` ile tekrar çağrıldığında `CANCELLED` vermeden `pieces_count==250` olarak güncellenmeli.
3. **Ground Silinmişse Geri Gelmesi:** `Ground` silindikten sonra `auto_ground=True` ile kırma çağrıldığında `Ground` yeniden oluşmalı.
4. **Hatalı Obje Adı:** `bm.fracture("OlmayanObje")` → exception fırlatmak yerine `{"ok": False, "error": "Object 'OlmayanObje' not found in scene"}` dönmeli.
5. **Blender Panel Uyumluluğu:** `bm.fracture(...)` sonrası Blender sağ panelinde (`Blob Matter → Fracture`) obje kırılmış listede görünmeli ve `Space` tuşuna basınca parçalar `Ground` üzerine düşüp dağılmalı.
