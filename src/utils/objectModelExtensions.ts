// Meltingplot fork: keys that the object model of our DSF has and @duet3d/objectmodel does not.
// ModelObject.update() of the package skips every key that is not `in` the instance, so it is enough to declare the key
// on the prototype. The value is null because update() accepts any type only for a null property. The first value from
// DSF makes it an own property, which the Object Model browser lists. Remove an entry as soon as the package has the key.
import { Heat } from "@duet3d/objectmodel";

// Mains frequency in Hz or null (Meltingplot/DuetSoftwareFramework#346)
Object.defineProperty(Heat.prototype, "mainsFrequency", { value: null, writable: true, configurable: true });
