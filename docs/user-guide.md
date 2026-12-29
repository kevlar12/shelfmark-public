# Using ShelfMark

ShelfMark keeps a list of your books, with photos of each one. You add a book by
photographing it; ShelfMark fills in most of the details. You check them and save.

The pictures here come from the demo catalogue. Its covers are plain drawings.

![The library](screenshots/library.png)

At the top of every page:

- **ShelfMark**: your library, all your books.
- **Series**, **Authors**, **Sets**: lists of each.
- **+ Add book**, or **Sign in** if ShelfMark has an admin password and you haven't typed it on
  this device. Without signing in you can look at everything and export it, but not change it.
  **Sign out** is at the bottom of every page.

## Adding a book

1. Press **+ Add book**.
2. Take a photo of the **front** and the **back**. Both are needed.
   On a phone, **Camera** opens the camera; **Gallery / file** picks a photo you already have.
3. If you can, add a close-up of the **barcode**. It is the surest way for ShelfMark
   to find the book. The spine and the imprint page (the page with the publisher's details)
   are optional.
4. Press **Continue**.

ShelfMark reads the barcode and looks the book up. It asks Google Books and Open Library,
and the national library catalogues of Scotland and Portugal. A note at the top says
what was found.

![After the lookup: the details found, ready to check](screenshots/review.png)

5. Check the form and fill in what is missing. Only the title is needed.
6. Press **Save**.

**Same ISBN as a book you have?** ShelfMark asks if it is another copy of the same edition, or a
different edition. Publishers sometimes use an ISBN again, and then each book keeps its own details.

**No barcode?** Older books often have none. Type the ISBN instead, if there is one, or
leave it empty and fill in the form by hand. **Find work by title** fills in the author,
first published year and series from library records.

**Where it is.** Under *My copy*, **Place** is the house or city, and **Shelf or room** is
where in it. ShelfMark remembers what you typed before, so the next book is quicker.

## Finding a book

- **Search** by title, author, series or ISBN.
- The first menu shows **All books**, or only those read, not read, lent,
  marked as collectibles, and so on.
- The second menu sorts by **Newest**, **Title** or **Author**. Titles sort without
  "The", "A", "O", "Os" and so on: *The Hound of the Baskervilles* is under H.
- On a book's page, press an author, series, place or shelf to see all the books that share it.
  The filters show above the list; press ✕ to remove one.

## A book's page

![A book's page](screenshots/book.png)

- **‹ ›** at the top go to the previous and next book in the list you came from.
- **Read** is a tick box. Tick it when you have read the book.
- **Collectible** is a tick box too, for books you keep as collectibles. It marks this copy
  only, not other copies of the same book.
- **Write a synopsis** opens a box for a few lines about the book. One synopsis is shared
  by every copy of the book in the same language.
- **Edit** changes anything, including the photos.
- **Delete** moves the book to the recycle bin. It asks first.

**Lending a book.** Press **Edit**, type a name in **Lent to**, and save. The book then
shows "On loan to …" in the list. When it comes back, set **Status** to *Owned*.

**Getting a deleted book back.** While there is something in the recycle bin, the library
shows a **Recycle bin** link near the top. Press **Restore** and the book returns as it was,
with its photos. **Restore all** brings back everything in the bin. After 30 days, books in
the bin are removed for good.

![The recycle bin](screenshots/bin.png)

## Series and box sets

A **story series** is books that belong together, like the Sherlock Holmes novels.
Give each book the series name and its number. On **Series**, press a series to see its
books in order.

A **box set** is a case holding several books. To add one, tick **This is a box set**
on the Add book page and photograph the case. Then, on the set's page, either
**Log a new book into this set** or attach books you already have. A set's place and shelf
are its books' place and shelf.

![A box set](screenshots/set.png)

## Several books at once

Go to the library (press **ShelfMark** at the top). Under the *Library* heading, press
**Select**, then tick the books (on a computer, shift-click ticks a
range). Then:

- **Edit selected**: change something on all of them at once, such as moving them to
  another shelf, marking them read or as collectibles, or adding them to a series.
- **Look up again**: ask the book services again, and choose which new details to keep.
  What you typed is kept unless you choose otherwise.
- **Export**: download them as a spreadsheet.
- **Find on Wikipedia**: link them to their Wikipedia articles.
- **Delete**: move them all to the recycle bin. It asks first, and says how many.

## Authors and Wikipedia

On **Authors**, **Link people to Wikidata** finds each person in Wikidata. Once linked,
their page shows a short biography and how their name is written in other languages.

On a book's page, **Find on Wikipedia** links the book to its Wikipedia article.
Nothing is linked unless you choose it.

Both need an email address, because Wikidata and Wikipedia only answer apps that give one.
If none was given yet, ShelfMark says how to add it.

## Exporting

**Export all … books**, above the list, downloads your library as a spreadsheet (CSV)
or as JSON. Choose the columns you want. Your choices are remembered for next time.

![Choosing what to export](screenshots/export.png)
