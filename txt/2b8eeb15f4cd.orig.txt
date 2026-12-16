By AmpedSoftware

15 December 2026 · 5 min read

Share

LinkedInXEmail

About this article

Articles 15 December 2026

5 min read

1,086 words

Assessing the authenticity of a video is becoming increasingly challenging for investigators and forensic practitioners. Websites and smartphone applications allow users to generate videos from a simple prompt or an image in just a few clicks. As the quality of these tools improves, distinguishing generated content from camera recordings requires more than a single analytical technique.

While industry offers several tools to automatically analyze and flag unreliable media, these solutions, despite their speed, suffer from two main drawbacks.

- First, because they are largely AI-based, they are difficult to deploy in compliance with strict forensic standards.

- Second, they remain prone to false positives and often fail to detect newer generative models. Consequently, further analysis is still required to confirm automated findings or catch manipulation that goes undetected.

This article presents an illustrative case in which a video examination based on partial information can lead to a misleading interpretation of its origin. This example highlights the importance of selecting complementary methods that address different properties of the evidence, and of distinguishing an absence of detected anomalies from positive support for authenticity.

Let’s consider the case of a highly realistic AI-generated video published on X, of two girls highlighting their lifelike details. The video demonstrates how the latest generative AI models create consistent textures and lighting that can be hard to distinguish from reality (see some frames below).

Metadata and Format Analysis

The first important point is that the media comes from the web: this fact has huge implications in terms of the authentication pipeline to be used and the outcome expectations from the various tools. Its chain of custody, indeed, is generally broken by definition, since social platforms heavily compress the content and resemble the file structure. Metadata and format analysis can expose just a few relevant entries, such as traces of X’s video processing and its typically used encoding libraries. However, no information identifying an original acquisition device or generation pipeline can be found in the video container. This is fully consistent with social media content where metadata describes the available encoding and video characteristics while the traces of the previous media processing are concealed by the platform processing that replaces or removes earlier information.

Therefore, metadata examination provided context for the available media but did not resolve the question of synthetic origin.

Visual and Temporal Consistency Analysis

In the next stage, we consider the visual structure of the scene and its evolution over time. In AI-generated content, features such as teeth, ears, hair, fingers, and accessories can provide useful targets because their visual consistency can be compared across changes in viewpoint, motion, and occlusion. In this example, for instance, there is a short sequence where the girl drank from a glass. As the glass partially obscured her teeth, consecutive frames can be compared to examine whether the visible structures changed coherently.

Another example is the earring worn by the girl on the left that is intermittently concealed by hair, allowing comparisons between appearances at different points in the sequence.

In this specific case, neither comparison revealed a clear spatial or temporal inconsistency in the inspected features. The video maintained convincing detail even during interactions that might expose generation artefacts.

Note that while these findings indicate that the selected visual checks revealed no anomalies, they do not establish that the scene is “original.” Although they support the hypothesis that the video is not AI-generated, this remains a subjective analysis based on a limited number of features.

Automated Deepfake Detection and Its Limitations

To complement this, we can apply an automatic detector designed to identify synthetic videos produced by diffusion-based models. Below, for instance, we report the results from the Amped Authenticate deepfake detector, which is trained on state-of-the-art features.

The tool outputs a frame-level confidence score indicating the confidence of synthetic generation. In the example shown, approximately 10% of the frames exceeded the detector’s threshold (0.50), indicating no strong evidence of manipulation. However, because these detection tools are themselves AI-based, their reliability can be heavily influenced by the characteristics of the test material. In this specific case, the video contained overlaid text and had undergone unknown post-processing prior to examination. Such factors must be accounted for when evaluating whether the input falls within the detector’s validated operating conditions.

At this stage, the appropriate conclusion was, therefore, that the automated analysis had not produced a strong detection result. It would have been unjustified to treat that outcome as confirmation of authenticity.

Beyond Automated Detection: Frame-Level Forensic Analysis

The preceding analysis evaluated the entire video using an automated approach. As noted earlier, such methods cannot capture forensic clues confined to individual frames. Examining selected frames can therefore extend an investigation beyond the full sequence.

Reflection Analysis: Testing Geometric Consistency

In this case, the visible mirror (see frames below) allowed us to assess whether the depicted objects and their reflections conform to a consistent imaging geometry. On this point, we must recall that reflections cannot be evaluated solely on intuitive visual plausibility, as their apparent positions depend on the spatial relationships among the camera, the mirror plane, and the reflected objects (these factors often mislead human perception).

Below, we illustrate this approach using the Reflection filter in Amped Authenticate, demonstrating that the reflections are geometrically inconsistent and that the video is therefore unreliable (see this article for further details on geometric reflection analysis).

This examination can be repeated across additional suitable frames to verify whether the inconsistency persists and strengthen the robustness of the findings.

Note also that the outcome of this analysis is fully defensible in court, as the method relies on an established mathematical model.

The Importance of Combining Complementary Forensic Methods

This case illustrates the value of combining complementary forensic methods, as each addresses a distinct dimension of the video:

- metadata analysis documented file structure and elements of its processing history;

- temporal inspection assessed the continuity of selected visual features across time;

- automated detection evaluated statistical patterns learned by a trained model;

- reflection analysis tested whether specific scene correspondences obeyed physical geometric constraints.

Because these techniques analyze different videos’ properties, their outputs must be interpreted holistically rather than treated as interchangeable votes. Here, global examinations yielded limited or inconclusive evidence of synthetic origin. Whereas the targeted reflection test uncovered a concrete anomaly, strongly indicating that the media content is unreliable.

Overall, this example shows how a convincing video can display coherent fine details and evade automated detectors while still harboring measurable physical inconsistencies. Integrating targeted, frame-level inspection was therefore essential to uncovering reliable forensic clues.

Tags: amped authenticateamped softwaredeepfakesvideo forensics

Featured videos Sponsored

All videos

-

S21 CCTV: Follow the Person and the Vehicle

Semantics 21 · 11 Dec 2026

-

Wiping Dozens of Drives in Parallel With Atola Taskforce 2

Atola Technology · 8 Dec 2026

-

Atola 25G Fiber Extension for TaskForce Imagers: Up to 50 Gb/s Imaging Over Fiber

Atola Technology · 30 Nov 2026
