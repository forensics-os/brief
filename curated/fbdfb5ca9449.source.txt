Elcomsoft Quick Triage gets AI Image Classifier

A single seized computer can easily hold thousands of pictures. Or tens of thousands. Or more. Viewing each one for just a second would take… you do the math. Nobody should have to go through thousands of pictures by hand. There are tools for that, and Elcomsoft Image Classifier is one of them. A mobile GeForce RTX 3050 can sort the same images in minutes – literally. That, by definition, is forensic triage.

Elcomsoft Image Classifier is a new tool introduced in Elcomsoft Quick Triage 2.04. You describe what you are looking for in plain English, and the tool finds the pictures that deserve a closer look. (We didn’t train on anything objectionable. We didn’t train it at all.) All images are processed locally, and none are sent to external servers. In this article, we explain how it works, how to adapt it to a case, and what it cannot do.

Two ways to use it

Elcomsoft Image Classifier is useful at two points in an investigation.

The first is triage in its purest form: is the game worth the candle? You have a computer or a flash drive, very little time, and one question: is there anything in these pictures that deserves attention? The classifier filters out what is of no interest, and you decide whether to dig deeper. This is a tool for customs officers, corporate security teams, and anyone who has to check what people carry on their flash drives.

The second is the lab. The images have already been collected with Elcomsoft Quick Triage, and there is time for a closer look. The investigator sorts them into categories, runs the searches the case calls for, and pieces the evidence together.

That is why the new tool works both ways: on its own, and as part of Elcomsoft Quick Triage.

How it works

Elcomsoft Image Classifier uses SigLIP 2, an AI model that Google trained to match pictures with text. We use the model with its original weights. Each category is defined by several short text descriptions, called prompts. The Photo ID category, for example, has five of them, including “a passport open at the photo page” and “a driver’s license card with a photo”.

The model measures how closely each picture matches every prompt. If the match is strong enough, the picture is added to the category. Pictures that match nothing go to “Other”.

There are 11 built-in categories: NSFW, weapons, money, documents and handwriting, receipts and invoices, photo ID, vehicles, payment cards, drugs, screenshots, and faces. We tuned the prompts for each of them and calibrated the thresholds on about 100,000 background images to limit false positives.

In this example, 369 of 5,000 test pictures were classified as vehicles. Every match has a confidence score, and weaker matches are marked in yellow. The selected photo of a pickup truck scored only 54%, so it is one of the matches to check by eye.

One picture can belong to several categories. In another test, a photo of banknotes next to a notepad was tagged as money (77%), documents and handwriting (68%), and receipts and invoices (65%).

From a hundred thousand pictures to a few hundred

We ran the classifier on a set of about a hundred thousand test pictures, most of them from public image datasets. It tagged 372 pictures as weapons and 135 as drugs, and it placed 84% of the set in “Other”. (If anything, this tells you how “safe” the public datasets really are.) An examiner looking for weapons could start with 372 pictures instead of the whole set.

An expert still needs to review the matches. You can correct categories by hand, for one picture or for many at once, and return to the original AI result at any time.

Adding your own category

Many image classifiers are trained to recognize a fixed list of subjects. Adding a new subject means collecting sample pictures and training the model again. In Elcomsoft Image Classifier, you describe the new category in words:

- Create a category and give it a name.

- Add prompts that describe what the pictures look like. We recommend three to eight short prompts per category.

- Choose one of five sensitivity presets, or enter an exact threshold.

- Run the classification and review the results. If there are too many wrong matches, make the category stricter. If you see too few matches, make it softer.

As a test, we created an “Animals” category with only two prompts. It found 2,033 pictures in the same set. A customs officer investigating wildlife trafficking could begin with a category like this, and then add more specific prompts, such as “a parrot in a cage” or “an ivory carving”.

We calibrated the thresholds for the built-in categories only. For your own categories, test the settings on pictures that you already know before you rely on the results.

Searching by description or by sample

For a one-time question, you can search without creating a category. Type a description, such as “a motorcycle on a road”, and the tool sorts the pictures by similarity to it. You can also use a picture as a sample, for example to find other photos of the same kind of object. The sample can come from the results or from outside the case.

You can narrow the results by category, date, camera model, data source, file name, or the presence of GPS coordinates.

Similarity scores in the two types of search have different scales. In our tests, the best result for a text query scored 0.12, while the closest match to a sample picture scored 0.82. Compare scores only within the same search, and do not treat a low number in a text search as a poor match.

Set up and test before you use it

Make sure to set it up and test before you use it on a real case, especially on the go. Prepare your portable version before you leave the office. The AI files take up about 1.4 GB and are not part of the installer. Download them once through the built-in update manager, and every portable version that you create afterwards will include them.

To load the model, the classifier needs about 2.4 GB of free RAM. If there is not enough, it shows a warning before loading. This is what we saw on a test system with 4 GB of RAM:

In the lab: work inside the project

Elcomsoft Image Classifier works as a separate utility and as part of Elcomsoft Quick Triage. In a project, you select folders from your data sources, and the results appear in the project tree. You can then export the pictures you need to the project’s open VHDX container. Exported pictures can be reviewed on another computer without the original media.

The classifier runs on graphics cards from any vendor through DirectML. Our laptop with an RTX 3050 processed nearly 50 pictures per second. Without a suitable graphics card, the tool switches to the CPU. A Core i7-12700H handles about 12 pictures per second, so 50,000 pictures would take a little over an hour. Virtual machines normally use the CPU as well.

What it does not do

Here goes “the honest reading”. Just kidding; even Claude no longer says that.

- It does not replace an expert. The tool can tag a harmless picture or miss a relevant one. An empty category does not prove that there is nothing to find. A 2024 academic study of AI-based forensic tools also reported misclassified pictures.

- It does not identify people. The “Faces” category finds pictures that contain faces.

- It does not detect child abuse material as such. The “NSFW” category covers adult content in general.

- It analyzes image files only. Deleted files, videos, and pictures embedded in documents are skipped.

- It works best in English. We tested prompts and searches in English and Russian, and English was more accurate.
