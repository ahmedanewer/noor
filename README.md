# نور — النسخة اللي بتشتغل في المتصفح

تطبيق ساكن بالكامل (ملفات ثابتة، مفيش سيرفر ولا قاعدة بيانات): الطالب بيفتح الرابط،
بيرفع كتابه أو صور صفحاته، وبعد كده بيسأل بالعربي. كل حاجة بتشتغل جوه المتصفح —
الكتاب نفسه مش بيطلع من جهاز الطالب.

## إيه اللي جواه

- **قراءة PDF في المتصفح** بـ pdf.js: نص كل صفحة، والصفحات اللي مفيهاش نص (سكانر) بتتحول صورة وتتقري بالـ OCR.
- **OCR عربي** بـ tesseract.js مع بيانات اللغة العربية (`vendor/lang/ara.traineddata.gz`) — شغال جوه Worker.
- **فهرسة وبحث** في `js/index-worker.js`: BM25 على مستوى الصفحة، في Worker منفصل، فكتاب ٣٠٠ صفحة مابيجمّدش التاب.
- **الأوضاع التلاتة**: سؤال بإجابة وصفحتها، ملخص PDF، امتحان بإجاباته وأماكنها.
- **موديل اختياري**: أي مزوّد متوافق مع OpenAI (مفتاح بيتخزن في `localStorage` بتاع المتصفح) أو Ollama محلي.
  من غير مفتاح، بيشتغل استخراجياً من الكتاب ويقول ده صريح في الواجهة.
- **تصدير PDF** عربي RTL في المتصفح (jsPDF + تشكيل عربي + خط مضمّن).

## تشغيل محلي

```bash
cd noor-web
python3 -m http.server 8085
# افتح http://localhost:8085
```

أي سيرفر ملفات ثابتة بيشتغل (مش محتاج build ولا npm).

## النشر على Cloudflare Pages

الملفات كلها ثابتة، فمفيش build step:

```bash
npx wrangler pages deploy noor-web --project-name noor
```

أو من لوحة Cloudflare: **Workers & Pages → Create → Pages → Connect to Git**،
اختار الريبو، وحدد **Build command**: فاضي، و **Build output directory**: `noor-web`.

حدود الخطة المجانية كافية: الملفات الأكبر عندنا ٤.٦ ميجا (ملف الـ wasm)، والحد ٢٥ ميجا للملف.

## الملفات

```
index.html          الواجهة
styles.css          التصميم (RTL، خط Tajawal محلي)
app.js              كل المنطق: رفع، قراءة، سؤال، ملخص، امتحان
js/arabic.js        تطبيع وتقطيع عربي + تشكيل + bidi
js/arabic-forms.js  جدول أشكال الحروف (متولّد من Unicode)
js/index-worker.js  الفهرس والبحث (BM25)
js/pdfexport.js     تصدير PDF عربي
vendor/             pdf.js · tesseract.js + ara · jsPDF
fonts/              DejaVu (للـ PDF) و Tajawal (للواجهة)
```
